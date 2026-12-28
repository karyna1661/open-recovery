# Your sessions survive a crash. Your place in them doesn't

A session with a coding agent holds hours of context: what you decided, what you tried, and what was about to happen. When the PC dies, most of that is still on the disk.

What you lose is your place.

You have to remember which tool you were using, which folder you were in, and which of a dozen open terminals mattered.

I built Open Recovery to answer that in one window.

![The sessions page after a crash](images/sessions.png)

## It started as a backup

On 28 November 2026, I set out to back up my OpenCode sessions.

The export command answered "Session not found" for sessions still in its database. In one case, all 293 messages were there.

A failed export didn't mean the session was lost.

Two days later, I tested a hard kill. A command wrote a row to a file. Then I killed the process. OpenCode recorded the command as an error even though the row existed.

An agent that trusts that record could repeat a payment that had already gone through.

So the job changed. Saving the chat was the easy part. The harder part was getting back to the right session and knowing what had really happened.

## One list, one button

Open Recovery reads the files that Claude Code and OpenCode already keep.

After an unexpected restart, the sessions you were using are at the top. Each one says whether it was interrupted, ended in error, or finished.

Restore opens a terminal in the right folder and continues the session.

If a Claude Code command had no saved result when the PC stopped, Open Recovery names it so you can check before running it again.

## The same files hold more

Those files also record every tool call and every token.

That gave the app three more pages.

**Tokens and cost** breaks down each month by tool, day, folder, and model. When a tool saved no cost, the page says so.

**Repeated failures** ranks what goes wrong most often and shows whether the rate is falling. For most failure types, it gives you a rule you can paste into the file your agent reads.

![Failures ranked by kind](images/failures.png)

**Working patterns** lists the messages you keep sending.

If you type "run the tests again" every week, it could be a rule. Add the date you made it one, and the page compares the weeks before and after.

No AI model is involved.

The app counts and matches exact words. That makes it less clever, but easier to check.

## What it can't do yet

It runs only on Windows.

It can't bring back a reply that was still being written when the power went out.

Everything stays on your PC. There is no account and nothing is uploaded.

The names and numbers in the pictures are made up.

Open Recovery is built to make coding agents recoverable.
