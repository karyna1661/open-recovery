# Open Recovery

Find the Claude Code and OpenCode sessions you were in when your PC stopped, and reopen the right one.

![The sessions page after a crash: three sessions that were active before the restart, with the details of one and a Restore button](docs/images/sessions.png)

Open Recovery is a Windows app that runs on your PC. It has no account, uploads nothing and uses no AI model. The names and numbers in these pictures are made up.

## What it does

- **Shows what was cut off.** After an unexpected restart, the sessions you were using are at the top, marked Interrupted, Ended in error or Idle.
- **Reopens the one you choose.** Restore opens a terminal in the right folder and runs `claude --resume` or `opencode --session`.
- **Warns before you repeat something.** If Claude Code ran a command and the PC stopped before the result was saved, the details name that command.
- **Counts tokens and cost** by month, tool, folder and model, from what the tools saved.
- **Ranks repeated failures,** and gives you a rule to paste into `CLAUDE.md` or `AGENTS.md`.
- **Finds the messages you keep sending.** Add the date you made one a rule, and see whether you still have to say it.

| Repeated failures | Working patterns |
|---|---|
| ![Failures ranked by kind, with the monthly rate](docs/images/failures.png) | ![Messages sent often, with the weekly rate before and after a rule](docs/images/patterns.png) |

![Tokens and cost for one month, by tool, day and folder](docs/images/tokens.png)

## Install

You need Windows, [Python 3.9 or later](https://www.python.org/downloads/), and Claude Code or OpenCode.

1. Download `open-recovery-0.2.0.zip` from [Releases](https://github.com/karyna1661/open-recovery/releases) and unpack it into a folder of its own.
2. Double-click `Open Recovery.exe`. It is not signed, so Windows may ask you to confirm the first time.

Keep the exe in that folder. To open it from the desktop, make a shortcut to it.

From the source, without the exe:

```powershell
python open_recovery.py app
```

To open it by itself when you sign in after a crash, run `python open_recovery.py app --at-sign-in on`. Turn it off with `off`.

## The address

The window shows a page that your own PC serves at `http://open-recovery.localhost:8765`. Other devices can't reach it. If another program uses port 8765, the app takes the next free one, up to 8769.

## What it reads and saves

It reads Claude Code's session files, OpenCode's database, and the token counts of Codex and Cline. It never changes them. The pages show titles, folders, times and counts. Working patterns also shows the words of messages you repeat.

Its own files are in `%LOCALAPPDATA%\Open Recovery`: counts, folder and model names, fingerprints and the dates of your rules, never the text of a conversation.

## More tools

- `python session_backup.py` copies your Claude Code sessions to `~/.scratch/session-durability/claude-sessions` and checks every copy. The copy is not encrypted and is on the same disk.
- `python open_recovery.py run` keeps a record of a risky command, so that you can tell later whether it happened. See [the execution record](docs/execution-record.md).

## Limits

- Windows only.
- It lists up to 40 recent sessions from each tool.
- OpenCode does not say whether a session is already open, so the app always asks first.
- Opening by itself after a crash has been tested with made-up crashes, not yet with a real one.
- Working patterns matches the same words, not the same meaning.
- Cost for Claude Code is what the tokens would cost at API prices. It is not your bill if you pay for a plan.

## Development

No packages are needed to run it. The browser checks need Node and Playwright.

```powershell
app\build.cmd              # builds Open Recovery.exe with the compiler in Windows
python -m unittest discover -s tests -p "test_*.py"
npm i playwright; npx playwright install chromium
node tests\nav_check.cjs
node tests\insights_check.cjs
node tests\usage_check.cjs
node tests\mock_check.cjs
node tests\workspace_check.cjs
python app\package.py      # makes the zip in dist\
node docs\shots.cjs        # takes the pictures again
```

`mock/open-recovery-mock.html` is a demo you can click through without any sessions.

The story behind it: [Your sessions survive a crash. Your place in them doesn't](docs/article.md).

Open Recovery is under the [MIT licence](LICENSE). The font is [Inter](https://rsms.me/inter/), under the [SIL Open Font License](fonts/Inter-LICENSE.txt).
