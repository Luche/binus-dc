# Instructions for AI agents

You are helping a BINUS Head of Department install or run `binus-dc` on their own computer. It approves digital
content on the BINUS CMS in a real browser window. Approvals are official and this tool cannot undo them.

## Rules

- **Never run without `--dry-run` until the user has seen the dry-run result and explicitly said to approve.**
  Installing, setting up and "try it" are not permission to approve.
- **Never ask for, read, type or store the user's password or MFA code.** They type it in the browser window, or save
  it themselves by running `binus-dc setup` in their own terminal.
- Run on the user's desktop, not in a cloud sandbox, container or WSL: they must see the browser window to sign in.
- The tool ticks every component and writes `OK` without watching any video. Say so before the first real run.
- Do not read or share the `profile-*` folders in `~/.binus-dc/` (signed-in browser sessions).

## Install

1. Ask the user for: BINUS email, department as written on the CMS page (e.g. `Data Science`), and running period
   (e.g. `2026, Even Semester`). Do not guess them.
2. Run the installer with the answers. It needs no administrator rights and asks no questions. It can take several
   minutes (it downloads Python and a browser), so use a long timeout or run it in the background.

   Windows (PowerShell):

   ```powershell
   irm https://raw.githubusercontent.com/Luche/binus-dc/main/install.ps1 -OutFile $env:TEMP\binus-dc-install.ps1
   powershell -ExecutionPolicy Bypass -File $env:TEMP\binus-dc-install.ps1 --email "EMAIL" --department "DEPARTMENT" --period "PERIOD"
   ```

   macOS / Linux:

   ```sh
   curl -LsSf https://raw.githubusercontent.com/Luche/binus-dc/main/install.sh | sh -s -- --email "EMAIL" --department "DEPARTMENT" --period "PERIOD"
   ```

   Do not pipe the Windows script into `iex`; Windows Defender blocks that. If the script itself is blocked, do not
   turn off Defender; follow "If Windows blocks the installer" in the README.
3. Your current shell may not have the new PATH. Use the full path the installer prints: normally
   `$env:USERPROFILE\.local\bin\binus-dc.exe` on Windows, `~/.local/bin/binus-dc` on macOS / Linux.
4. Check it with `binus-dc --help`, then do the dry run below.

To change a setting later: `binus-dc setup --period "2027, Odd Semester"` (the other settings are kept).

## Run

1. Tell the user a browser window will open, and that they have 5 minutes to enter their password and approve MFA there.
2. Run `binus-dc --dry-run` in the background; a run can take many minutes. Follow its output, or
   `~/.binus-dc/logs/YYYY-MM-DD.log`. Do not use `--headless` for the first sign-in.
3. Show the user the period, the department, and the items marked `would approve` per course, plus anything skipped or
   failed. In a dry run, `approved` in the last line means "would be approved".
4. Ask whether to approve them for real. Suggest a small first run: `binus-dc --course "COURSE" --limit 1`.
5. After a clear yes, run `binus-dc` with only the scope they agreed to (`--course`, `--limit`, `--period`).
6. Report the counts from the last line. Exit code 0 = no errors; 1 = something failed, see the log.

## Problems

| Message | What to do |
|---|---|
| `Not set up yet` | Run `binus-dc setup` with `--email`, `--department` and `--period`. |
| `Department not found` / `Running period not found` | The message shows valid values; ask the user which one, then run setup again. |
| `Login did not complete in time` | Run again; the user must finish sign-in in the browser window. |
| `Could not start the browser` | Close other binus-dc windows, then run setup again; on Windows also try `--browser edge`. |
