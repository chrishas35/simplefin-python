import datetime as dt
import json

import pytest
import pytest_httpx

import simplefin.client
from simplefin import AccountSet, SimpleFINClient, SyncState, UnexpectedResponseError
from simplefin.sync import AccountState, merge, window_start

NOW = dt.datetime(2026, 12, 22, 12, tzinfo=dt.UTC)
EARLIEST = dt.datetime(2026, 9, 24, tzinfo=dt.UTC)


def ts(days_ago: float) -> int:
    return int((NOW - dt.timedelta(days=days_ago)).timestamp())


def txn(id_: str | None, days_ago: float, **extra) -> dict:
    return {
        "id": id_,
        "posted": ts(days_ago),
        "amount": "-1.00",
        "description": "x",
        **extra,
    }


def response(*accounts: dict, errors: list[str] | None = None) -> dict:
    return {
        "errors": errors or [],
        "accounts": [{"id": "A", "transactions": [], **a} for a in accounts],
    }


def merge_response(state: SyncState, data: dict, **kwargs):
    return merge(
        state, AccountSet.from_dict(data), now=NOW, first_cursor=EARLIEST, **kwargs
    )


def ids(pairs) -> list[tuple[str, str]]:
    return [(account_id, t.id) for account_id, t in pairs]


@pytest.fixture(autouse=True)
def frozen_now(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(simplefin.client, "utcnow", lambda: NOW)


# Pure logic


def test_state_round_trips_through_json():
    result = merge_response(
        SyncState(), response({"transactions": [txn("t1", 2), txn("t2", 1)]})
    )

    saved = json.loads(json.dumps(result.state.to_dict()))

    assert SyncState.from_dict(saved) == result.state
    assert saved["version"] == 1
    assert saved["accounts"]["A"]["cursor"] == ts(0)


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"version": 2, "accounts": {}},
        {"version": 1, "accounts": []},
        {"version": 1, "accounts": {"A": {"cursor": 1}}},
        {"version": 1, "accounts": {"A": {"cursor": "x", "seen": {}}}},
    ],
)
def test_state_from_dict_rejects_bad_data(data: dict):
    with pytest.raises(ValueError):
        SyncState.from_dict(data)


def test_first_merge_returns_everything_oldest_first():
    result = merge_response(
        SyncState(),
        response(
            {"transactions": [txn("t2", 1), txn("t1", 3)]},
            {"id": "B", "transactions": [txn("t1", 2)]},
        ),
    )

    # IDs are only unique within an account, so B's t1 isn't a repeat of A's
    assert ids(result.new) == [("A", "t1"), ("B", "t1"), ("A", "t2")]
    assert result.state.accounts["A"].cursor == NOW


def test_merge_drops_transactions_seen_before():
    first = merge_response(SyncState(), response({"transactions": [txn("t1", 2)]}))

    second = merge_response(
        first.state, response({"transactions": [txn("t1", 2), txn("t2", 1)]})
    )

    assert ids(second.new) == [("A", "t2")]


def test_merge_drops_a_repeat_within_one_response():
    result = merge_response(
        SyncState(), response({"transactions": [txn("t1", 2), txn("t1", 2)]})
    )

    assert ids(result.new) == [("A", "t1")]


def test_merge_keeps_a_late_backdated_transaction():
    first = merge_response(SyncState(), response({"transactions": [txn("t1", 1)]}))

    # Posted three days before the cursor, but inside the overlap
    second = merge_response(first.state, response({"transactions": [txn("t0", 4)]}))

    assert ids(second.new) == [("A", "t0")]
    assert second.state.accounts["A"].cursor == first.state.accounts["A"].cursor


def test_merge_forgets_ids_older_than_the_overlap():
    first = merge_response(
        SyncState(), response({"transactions": [txn("old", 20), txn("t1", 1)]})
    )
    assert set(first.state.accounts["A"].seen) == {"t1"}


def test_merge_remembers_an_id_by_its_later_time():
    # Bridge may select by transacted_at, so an ID lives until both are old
    result = merge_response(
        SyncState(),
        response({"transactions": [txn("t1", 1), txn("t0", 9, transacted_at=ts(8))]}),
        overlap=dt.timedelta(days=5),
    )

    assert set(result.state.accounts["A"].seen) == {"t1"}


def test_pending_transactions_are_reported_and_not_remembered():
    pending = {"id": "p1", "posted": 0, "amount": "-5.00", "pending": True}
    data = response({"transactions": [txn("t1", 2), pending]}, errors=["x"])

    result = merge_response(SyncState(), data)

    assert ids(result.pending) == [("A", "p1")]
    assert ids(result.new) == [("A", "t1")]
    assert set(result.state.accounts["A"].seen) == {"t1"}
    assert result.state.accounts["A"].cursor == dt.datetime.fromtimestamp(ts(2), dt.UTC)


def test_a_transaction_with_no_posted_time_is_pending():
    result = merge_response(
        SyncState(), response({"transactions": [{"id": "p1", "amount": "1"}]})
    )

    assert ids(result.pending) == [("A", "p1")]
    assert result.new == ()


def test_merge_rejects_a_posted_transaction_without_an_id():
    with pytest.raises(ValueError, match="no ID"):
        merge_response(SyncState(), response({"transactions": [txn(None, 1)]}))


def test_a_clean_sync_moves_every_cursor_to_now():
    result = merge_response(SyncState(), response({}))

    assert result.state.accounts["A"] == AccountState(cursor=NOW)
    assert result.new == ()


def test_a_saved_cursor_does_not_bring_back_a_forgotten_transaction():
    now = NOW + dt.timedelta(microseconds=500_000)
    data = response({"transactions": [txn("edge", 7), txn("t1", 1)]})
    first = merge(
        SyncState(), AccountSet.from_dict(data), now=now, first_cursor=EARLIEST
    )
    saved = SyncState.from_dict(json.loads(json.dumps(first.state.to_dict())))

    second = merge(saved, AccountSet.from_dict(data), now=now, first_cursor=EARLIEST)

    assert first.state == saved
    assert second.new == ()


def test_a_new_account_with_errors_starts_at_the_first_cursor():
    result = merge_response(SyncState(), response({}, errors=["Reconnect"]))

    assert result.state.accounts["A"] == AccountState(cursor=EARLIEST)


def test_merge_keeps_accounts_missing_from_the_response():
    first = merge_response(SyncState(), response({"transactions": [txn("t1", 1)]}))

    second = merge_response(first.state, response({"id": "B"}))

    assert second.state.accounts["A"] == first.state.accounts["A"]
    assert "B" in second.state.accounts


def test_merge_reports_errors_and_accounts():
    result = merge_response(SyncState(), response({}, errors=["Reconnect"]))

    assert result.errors == ("Reconnect",)
    assert [a.id for a in result.accounts] == ["A"]


def test_stale_account_keeps_its_cursor():
    first = merge_response(
        SyncState(), response({"transactions": [txn("t1", 1)]}, errors=["x"])
    )

    second = merge_response(first.state, response({}, errors=["Reconnect"]))

    assert second.state.accounts["A"].cursor == first.state.accounts["A"].cursor
    assert first.state.accounts["A"].cursor == dt.datetime.fromtimestamp(ts(1), dt.UTC)


def test_merge_skips_what_is_older_than_the_accounts_own_window():
    # Another account's older cursor made the request reach back further
    first = merge_response(SyncState(), response({"transactions": [txn("t1", 1)]}))

    second = merge_response(
        first.state,
        response({"transactions": [txn("old", 30), txn("t2", 0.5)]}),
    )

    assert ids(second.new) == [("A", "t2")]


def test_state_keeps_the_overlap_it_was_pruned_with():
    result = merge_response(SyncState(), response({}), overlap=dt.timedelta(days=3))

    saved = json.loads(json.dumps(result.state.to_dict()))

    assert saved["overlap"] == 3 * 86400
    assert SyncState.from_dict(saved).overlap == dt.timedelta(days=3)


def test_state_without_an_overlap_uses_the_default():
    state = SyncState.from_dict({"version": 1, "accounts": {}})

    assert state.overlap == dt.timedelta(days=7)


def test_a_larger_overlap_does_not_bring_back_forgotten_transactions():
    first = merge_response(
        SyncState(),
        response({"transactions": [txn("old", 6), txn("t1", 1)]}),
        overlap=dt.timedelta(days=3),
    )
    assert set(first.state.accounts["A"].seen) == {"t1"}

    # "old" was forgotten, and the server returns it for the wider window
    second = merge_response(
        first.state,
        response({"transactions": [txn("old", 6), txn("t1", 1), txn("t2", 0.5)]}),
        overlap=dt.timedelta(days=10),
    )

    assert ids(second.new) == [("A", "t2")]
    assert second.state.overlap == dt.timedelta(days=10)


def test_a_smaller_overlap_applies_at_once():
    first = merge_response(SyncState(), response({"transactions": [txn("t1", 1)]}))

    second = merge_response(
        first.state,
        response({"transactions": [txn("late", 5), txn("t1", 1)]}),
        overlap=dt.timedelta(days=3),
    )

    # Posted 5 days before the cursor, past the smaller overlap
    assert second.new == ()
    assert second.state.overlap == dt.timedelta(days=3)


def test_window_start_without_state_is_the_longest_range():
    assert window_start(SyncState(), NOW) == (dt.date(2026, 9, 24), False)


def test_window_start_is_the_earliest_cursor_less_the_overlap():
    state = SyncState(
        accounts={
            "A": AccountState(cursor=NOW - dt.timedelta(days=2)),
            "B": AccountState(cursor=NOW - dt.timedelta(days=30)),
        }
    )

    assert window_start(state, NOW) == (dt.date(2026, 11, 15), False)
    assert window_start(state, NOW, account_id="A") == (dt.date(2026, 12, 13), False)
    # An account the state hasn't seen gets the longest range
    assert window_start(state, NOW, account_id="C") == (dt.date(2026, 9, 24), False)


def test_window_start_is_cut_to_the_limit():
    state = SyncState(accounts={"A": AccountState(cursor=NOW - dt.timedelta(days=200))})

    assert window_start(state, NOW) == (dt.date(2026, 9, 24), True)


# The client


def test_sync_first_run_asks_for_the_longest_range(
    httpx_mock: pytest_httpx.HTTPXMock,
):
    httpx_mock.add_response(
        json=response({"transactions": [txn("t1", 2)]}, errors=["Reconnect"])
    )

    with SimpleFINClient("https://mock-simplefin/") as client:
        result = client.sync()

    request = httpx_mock.get_request()
    assert request is not None
    assert request.url.params["start-date"] == str(int(EARLIEST.timestamp()))
    assert "pending" not in request.url.params
    assert ids(result.new) == [("A", "t1")]
    assert result.errors == ("Reconnect",)
    assert not result.truncated


def test_sync_twice_returns_each_transaction_once(
    httpx_mock: pytest_httpx.HTTPXMock,
):
    httpx_mock.add_response(json=response({"transactions": [txn("t1", 3)]}))
    httpx_mock.add_response(
        json=response({"transactions": [txn("t1", 3), txn("t2", 1)]})
    )

    with SimpleFINClient("https://mock-simplefin/") as client:
        first = client.sync()
        saved = json.loads(json.dumps(first.state.to_dict()))
        second = client.sync(SyncState.from_dict(saved))

    _, second_request = httpx_mock.get_requests()
    # The first sync was clean, so the cursor is now, less the seven-day overlap
    assert second_request.url.params["start-date"] == str(
        int(dt.datetime(2026, 12, 15, tzinfo=dt.UTC).timestamp())
    )
    assert ids(first.new) == [("A", "t1")]
    assert ids(second.new) == [("A", "t2")]


def test_sync_one_account_with_pending_and_overlap(
    httpx_mock: pytest_httpx.HTTPXMock,
):
    httpx_mock.add_response(json=response({}))
    state = SyncState(accounts={"A": AccountState(cursor=NOW)})

    with SimpleFINClient("https://mock-simplefin/") as client:
        client.sync(
            state, account_id="A", overlap=dt.timedelta(days=1), include_pending=True
        )

    request = httpx_mock.get_request()
    assert request is not None
    params = request.url.params
    assert params["account"] == "A"
    assert params["pending"] == "1"
    assert params["start-date"] == str(
        int(dt.datetime(2026, 12, 21, tzinfo=dt.UTC).timestamp())
    )


def test_sync_reports_truncation(httpx_mock: pytest_httpx.HTTPXMock):
    httpx_mock.add_response(json=response({}))
    state = SyncState(accounts={"A": AccountState(cursor=NOW - dt.timedelta(days=200))})

    with SimpleFINClient("https://mock-simplefin/") as client:
        assert client.sync(state).truncated


def test_sync_fetches_a_new_account_in_full(httpx_mock: pytest_httpx.HTTPXMock):
    state = SyncState(accounts={"A": AccountState(cursor=NOW)})
    httpx_mock.add_response(
        json=response({}, {"id": "B", "transactions": [txn("b1", 1)]})
    )
    httpx_mock.add_response(
        json=response(
            {"id": "B", "transactions": [txn("b0", 30), txn("b1", 1)]},
            errors=["Reconnect B"],
        )
    )

    with SimpleFINClient("https://mock-simplefin/") as client:
        result = client.sync(state)

    first, second = httpx_mock.get_requests()
    assert first.url.params["start-date"] == str(
        int(dt.datetime(2026, 12, 15, tzinfo=dt.UTC).timestamp())
    )
    assert second.url.params["account"] == "B"
    assert second.url.params["start-date"] == str(int(EARLIEST.timestamp()))
    assert ids(result.new) == [("B", "b0"), ("B", "b1")]
    assert result.errors == ("Reconnect B",)
    assert set(result.state.accounts) == {"A", "B"}


def test_sync_leaves_out_a_new_account_it_could_not_backfill(
    httpx_mock: pytest_httpx.HTTPXMock,
):
    state = SyncState(accounts={"A": AccountState(cursor=NOW)})
    httpx_mock.add_response(
        json=response({}, {"id": "B", "transactions": [txn("b1", 1)]})
    )
    httpx_mock.add_response(json=response(errors=["Reconnect B"]))

    with SimpleFINClient("https://mock-simplefin/") as client:
        result = client.sync(state)

    # B isn't reported or remembered, so the next sync backfills it again
    assert result.new == ()
    assert [a.id for a in result.accounts] == ["A"]
    assert set(result.state.accounts) == {"A"}
    assert result.errors == ("Reconnect B",)


def test_sync_rejects_a_negative_overlap():
    with (
        SimpleFINClient("https://mock-simplefin/") as client,
        pytest.raises(ValueError, match="overlap"),
    ):
        client.sync(overlap=dt.timedelta(days=-1))


def test_sync_raises_for_a_posted_transaction_without_an_id(
    httpx_mock: pytest_httpx.HTTPXMock,
):
    httpx_mock.add_response(json=response({"transactions": [txn(None, 1)]}))

    with (
        SimpleFINClient("https://mock-simplefin/") as client,
        pytest.raises(UnexpectedResponseError, match="no ID"),
    ):
        client.sync()


def test_utcnow_is_aware(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.undo()

    assert simplefin.client.utcnow().tzinfo is dt.UTC
