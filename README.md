# binus-dc

Approves BINUS CMS digital content as Head of Department
(acadservices → CMS → Course Development → Digital Content → Entry Digital Content Approval).

For every course in the chosen period and department, each item with status **Approved by Reviewer** gets
every component ticked, `OK` in every comment and in the note, then **Approve**. It does not watch or check the videos.

It drives a real browser and clicks the same buttons you would. It is unofficial: if the site changes, it may stop
working. **Always preview with `--dry-run` first.**

## Install

No Python or other tools needed, and no administrator rights. The installer gets everything (uv, Python, the browser),
then asks a few setup questions. Prefer not to do it yourself? See [Let an AI agent do it](#let-an-ai-agent-do-it).

**Windows** — paste into PowerShell (not tested on a real Windows computer yet):

```powershell
irm https://raw.githubusercontent.com/Luche/binus-dc/main/install.ps1 -OutFile $env:TEMP\binus-dc-install.ps1
powershell -ExecutionPolicy Bypass -File $env:TEMP\binus-dc-install.ps1
```

**macOS / Linux** — paste into Terminal:

```sh
curl -LsSf https://raw.githubusercontent.com/Luche/binus-dc/main/install.sh | sh
```

Setup asks for:

- **Browser** — press Enter for the default (Chromium on Windows and Linux, WebKit on macOS), or type `edge` or
  `chrome` to use the one already on your computer.
- **BINUS email**, **department** and **running period** — department exactly as written on the CMS page.
- **Microsoft password** — kept in Windows Credential Manager or the macOS Keychain, never in a file. Press Enter to
  skip it and type it in the browser window instead.

Run `binus-dc setup` again any time to change these, for example when a new semester starts.

### If Windows blocks the installer

Do the same by hand:

1. `winget install --id astral-sh.uv -e`
2. Open a new PowerShell window, then:
   ```powershell
   uv tool install --force --python 3.13 https://github.com/Luche/binus-dc/archive/refs/heads/main.zip
   uv tool update-shell
   ```
3. Open a new PowerShell window, then: `binus-dc setup`

## Use

Open a new terminal window after installing, then:

```sh
binus-dc --dry-run            # first run: sign in (approve MFA if asked) and preview; never clicks Approve
binus-dc --limit 1            # a small first real run: at most one item per course
binus-dc                      # approve everything that is waiting
```

| Option | Meaning |
|---|---|
| `--dry-run` | Fill in the forms but never click Approve. |
| `--course TEXT` | Only courses whose name contains this text, e.g. `DTSC6007001`. |
| `--limit N` | At most N items per course. |
| `--period "2027, odd"` | Another running period, for this run only. |
| `--department NAME` | Another department, for this run only. |
| `--browser NAME` | Another browser, for this run only. |
| `--headless` | No browser window (only once you are signed in). |
| `--json` | Print progress as JSON lines, for scripts. With `--dry-run`, lists every pending item with an ID. |
| `--items FILE` | Handle only the item IDs in this JSON file (a list). Items submitted again or no longer pending are skipped. |

In a container, `BINUS_DC_SANDBOX=0` turns off Chromium's sandbox and `BINUS_DC_PAC` sets the URL of a proxy rules (PAC) file.

The Microsoft sign-in is remembered between runs.

## Let an AI agent do it

Use an agent that can run commands on your own computer, such as Claude Code, Codex CLI, Gemini CLI or Cursor. A chat
website cannot do this. Open the agent and paste one of these prompts.

**Install it:**

```text
Install binus-dc on this computer for me. First read and follow
https://raw.githubusercontent.com/Luche/binus-dc/main/AGENTS.md
Ask me for my BINUS email, department and running period. Then do a dry run and show me what it would approve.
Do not approve anything yet, and never ask me for my password: I will type it in the browser window.
```

**Do the approvals:**

```text
Use binus-dc to handle my BINUS digital content approvals. First read and follow
https://raw.githubusercontent.com/Luche/binus-dc/main/AGENTS.md
Start with a dry run and show me the list per course. Approve for real only after I say yes, then give me a summary.
```

**Start a new semester:**

```text
Change my binus-dc running period to "2027, Odd Semester", following
https://raw.githubusercontent.com/Luche/binus-dc/main/AGENTS.md
Then do a dry run and show me the result. Do not approve anything yet.
```

Never paste your password or MFA code into the agent. The agent will see the course and item names the tool prints.

## Your data

binus-dc keeps its files on your computer, in `~/.binus-dc/` (on Windows `C:\Users\<you>\.binus-dc\`; move it with
`BINUS_DC_HOME`): `config.env` (settings, no password), `profile-*/` (browser sessions) and `logs/` (daily logs). The
password, if you saved it, is in the keychain under the service `binus-dc`.

## Update / uninstall

Update: run the install command again. Press Enter at each question to keep your settings.

Uninstall:

```sh
uv tool uninstall binus-dc
```

Then delete the `.binus-dc` folder in your home folder, and the `binus-dc` entry in Credential Manager (Windows) or
Keychain Access (macOS).
