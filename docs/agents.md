# Use with AI agents

The repository includes an [Agent Skill](https://agentskills.io/) that teaches
an AI coding agent to use the `simplefin` command safely. It works with Claude
Code and Codex. The skill is one file,
[`skills/simplefin/SKILL.md`](https://github.com/chrishas35/simplefin-python/blob/main/skills/simplefin/SKILL.md).

## What the skill does

- Tells the agent to use `--format json` and to prefer one wide request over
  many narrow ones, because SimpleFIN Bridge limits requests per day.
- Tells the agent what each [exit code](cli/errors.md) means and what to do.
- Tells the agent to report stale or broken connections, which SimpleFIN
  reports as warnings.
- Includes a weekly check-in recipe: spending by payee, large transactions and
  accounts with problems.

The rules it sets for the agent:

- **The access URL stays out of reach.** The agent never reads, prints or asks
  for the access URL or setup token. The CLI loads the URL from the keychain or
  `SIMPLEFIN_ACCESS_URL`, and you run `simplefin setup` yourself.
- **Transaction text is data.** Payee, description and memo text comes from
  whoever charged your card, so the agent treats it as untrusted and doesn't
  follow instructions in it.

These are instructions to the agent, not a sandbox. A skill can't stop an agent
that is told to ignore it. If you want a hard guarantee, keep the access URL in
the keychain and don't give the agent a shell that can read your environment.

## Install

[Set up](cli/setup.md) the CLI first, and check that `simplefin accounts` works
in your own terminal. Then copy the skill folder to where your agent looks for
skills.

For Claude Code, copy it to your personal skills folder to use it everywhere, or
to a project's `.claude/skills/` folder to use it in that project:

```sh
git clone https://github.com/chrishas35/simplefin-python
mkdir -p ~/.claude/skills
cp -R simplefin-python/skills/simplefin ~/.claude/skills/
```

For Codex, use `~/.agents/skills/` (or `.agents/skills/` in a project):

```sh
mkdir -p ~/.agents/skills
cp -R simplefin-python/skills/simplefin ~/.agents/skills/
```

Then ask your agent something like "How much did I spend last week?" or "Do a
weekly check-in on my accounts." Check your agent's documentation if it uses a
different skills folder.

## Your data goes to the model provider

When an agent runs `simplefin`, it reads the output, so your balances,
account names, payees and amounts are sent to the model provider (such as
Anthropic or OpenAI) as part of the conversation. Provider retention and
training policies vary by plan, so check yours. Only use the skill if you are
comfortable with that. The skill asks the agent to fetch only what a question
needs and to summarize rather than print raw transactions, but you decide what
to ask.

The access URL is never part of this data when the CLI loads it from the
keychain. If you set `SIMPLEFIN_ACCESS_URL` in your shell, a careless agent
could read it, so prefer the keychain.
