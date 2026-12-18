
# The LLM assistant — who answers, and what may be said to them

`script/todo/assistant/` is what `Assistant › IA › LLM` runs: it recognises the
model server listening on a port, reads what that server announces it can do,
keeps the ones you chose, and holds the conversation.

## A port says where to knock, never who answers

This is the one thing to understand before reading any of the code. Port 8080
hosts llama.cpp, LocalAI **and** Open WebUI; port 5000 hosts
text-generation-webui **and** TabbyAPI; `/v1/models` is served by twelve of
the thirteen families. A port therefore opens the question — it never answers
it.

Identity is read in the **body** of a response, by a ladder of fourteen
stages over twelve ports, first agreement wins. The order of that ladder
carries the whole reasoning. LocalAI re-serves Ollama's native API **in
full** — `/api/tags`, `/api/show`, `/api/ps`, `/api/version` — down to the
`Ollama is running` string on `/`. The endpoints that look like Ollama's
therefore do not identify Ollama. LocalAI is separated **first**, by
`GET /readyz`, which Ollama does not have and answers 404 on; the Ollama
stage is reachable only because that separation already happened. Moving the
LocalAI stage further down names every LocalAI machine "ollama".

`identify()` is pure — it takes bytes already read — so the order of the
ladder is verified without opening a socket. `collect()` is transport only,
and it emits GET alone, with no body and no `Authorization` header: a scan
must not be able to load a model or spend a token.

## Announcing a model is not serving it

A catalogue says what a server KNOWS how to run; it does not say what it
currently holds in memory. A distributed engine announces hundreds of models
and keeps one loaded at a time, so retaining the first of the catalogue opens
a conversation whose every question returns a refusal — and the refusal only
arrives AFTER the first question. `Fingerprint` therefore carries `models`
and `served` apart, and an EMPTY `served` reads "the server does not say",
never "nothing is servable": almost none expose an endpoint that answers the
question, and taking their silence for a refusal would make every one of them
unusable.

What is loaded changes while you use it, so the question is asked again when
a conversation opens, not once and for all. That reading knocks on one path,
and only for the software that distinguishes the two. `/model` picks another
model on the same server — `/model <text>` filters, because no list of
several hundred is chosen by eye.

## What a turn costs, and where that goes

The answer arrives IN A STREAM, token by token, and that is what makes the
first-token delay observable — the one measure that separates a slow server
from a slow model, and that no after-the-fact timing recovers. A footer closes
every answer with its duration, its token counts, its throughput and that
delay.

Two of those numbers come from HERE and two come from the SERVER, and the
difference decides what may be shown. The duration and the first-token delay
are read off this machine's clock and always exist. The token counts come from
the server, which does not always send them: a stream carries them only when
the option asked for them, and not every piece of software honours it. A
missing count is UNKNOWN and shows as a dash, never as a zero — a zero would
read as a server standing still just after it answered.

`/tui` opens the live screen: the table of timings, the conversation itself —
questions AND answers, the current one filling in as it arrives — and an input
to ask the next. The generation runs on a THREAD, never on the event loop — a
generation lasts minutes, and on the loop the whole screen freezes, keys
included, with nothing to say it is alive. While an answer streams, the screen
counts FRAGMENTS and characters, which it observes itself; the token count and
the throughput appear only once the server has sent them.

Its shortcuts avoid bare letters, and that is not a taste: the input keeps the
focus for the screen's whole life, since that is where questions are typed, so
a bare letter is written into the field instead of reaching its action — and
the shortcut passes for dead with nothing to say so. `escape` goes back,
`ctrl+t` folds the timings away, `f2` opens the settings, `ctrl+c` leaves.

`f2` keeps what you choose in your own preferences, never in the repository:
the theme among those Textual ships, a colour for questions and one for
answers — a theme role or a typed hex, so a shade picked on a dark background
does not vanish on a light one — which timing columns to show, the time of
each turn, and whether the REASONING of a model that thinks is displayed.
Those thinking tokens are counted and paid in the answer's token count while
being invisible: a short answer can cost ten times its length, and the
throughput then describes work nothing on screen accounts for.

Each turn also appends one line to a monthly JSONL journal under `private/`:
timings, counts, model served, tool, end reason. It carries NO text of the
exchange — a short fingerprint of the question groups repeats instead, and
`private/` becomes public along with a public fork.

## Conversations are kept, and resumed

The exchange itself is written AS IT HAPPENS, one turn per line, under
`~/.erplibre/assistant/sessions/` — outside the repository, the directory in
0700 and the files in 0600, because `~/.erplibre` is readable by every account
on the machine and a conversation carries what was typed into it. Writing only
on the way out writes almost never: a conversation rarely ends through the
door — the terminal closes, the link drops, someone interrupts.

A session's file name carries the DATE and a session identifier. The date so
the list sorts and reads; the identifier so two sessions never land on each
other — a name taken from the turn count alone, which is what the export used,
silently overwrites any conversation of the same length.

`Free question` therefore opens on the kept sessions, most recent first, each
shown by its date, its model and the QUESTION that opened it: a date and a
model do not tell two conversations of the same afternoon apart. Resuming
loads the turns back into the history — the model receives, on the next turn,
what it would have received without the interruption — and the rest is
appended to the SAME file, against the server and model that session recorded
when the registry still knows them. `/new`, `/model` and Ctrl+N empty the
history AND open a new session in the same folder: left in the same file, the
dropped turns would come back with the next ones at the first resume.

A session may belong to a FOLDER, and the folder is nothing but a name its
sessions claim: nothing declares it, nothing creates it, and the last session
to leave makes it vanish — which spares a second list to keep in agreement
with the first. Its defaults — server, model, tool — are those of its most
recent session, so a NEW conversation in it keeps the thread's model without
being told to, and nothing kept up to date can lie about it; opening a folder
changes nothing until a conversation actually opens. Filing appends a line
rather than rewriting the first one: remaking the file would lose the turns
another writer is appending at that moment, and the last line wins.

EVERY screen writes, because they all speak to the same conversation: the
line-by-line loop, the timings screen and the full-screen form. One that did
not would cut the thread exactly where the screen was changed, and nothing
would say so. What is written is what ENTERS the history and nothing else — a
failed turn leaves the question on disk but never returns it, and an answer
cut before its first word is not an exchange.

## An agent's declared tools are the ones it gets

A specialised agent declares, in its header, the tools it is trusted with.
Honouring that header is what makes it useful — and several of them name
`Write`, `Edit` and `Bash`, so the call may write into the working tree, where
every other path in this package imposes read-only by FLAGS.

That right is therefore stated twice before anything runs: the menu label
counts the agents that can write before you go in, and the agent's own sheet
names its writing tools before the question is asked. The list of what counts
as writing is CLOSED, so an unknown tool is not deemed harmless — it is merely
unknown, which is why the full tool list is shown beside the warning.

## A detached agent outlives the menu

An agent run in the background survives the menu that started it, so it has no
terminal left to write to: its output goes to a file, and what is known of it
at launch goes to a second one beside it. Two files because the first is
written by the PROCESS and the second by the launcher — mixing them would have
two authors writing into a file one of them truncates on opening.

The OUTPUT decides the state, the pid only guesses. A process identifier is
recycled, so questioning the one of a finished agent may reach a live
stranger; an output carrying the complete envelope therefore reads FINISHED
whatever the pid, and the pid only tells "not finished yet" from "gone without
returning anything". Gone is said as such rather than left running forever.

The question goes on standard input here too: a command line is readable by
every account on the machine, and that does not change because the call takes
longer.

## An address never becomes prompt text

An SSH alias, a host name, an IP address, a VM name all designate machines
that announce themselves nowhere else. Each retained server therefore carries
an opaque **handle** — `server-1` — assigned by its rank at load, and that is
the only form allowed to circulate: `redacted()` renders `server-1 (ollama)`,
and that is what may reach a prompt, a command argument or a file the
repository tracks. The host, the port and the label serve the menu display
and the private configuration, and stop there.

The restraint is structural because it **cannot** be a filter. The
repository's detector recognises addresses, e-mails and account paths, and
returns an empty list in front of a host name, an SSH alias or a database
name. What no guard rail ever sees go past must not be in a position to go
past.

## The menu

`Assistant › IA › LLM` carries seven entries.

| Entry | What it does |
|-------|--------------|
| Free question | the conversation with the server in use, or the remote fallback when no local one answered |
| gpt tools | the catalogue, compatible ones first, picked by letter |
| Known servers | list, pick, add by hand, delete |
| Search for a server… | six sources, from the loopback to a typed network |
| Server card | what the server in use announces it can do |
| Models on a server | install or remove a model where the family allows it; present ones are picked by letter |
| Copy this AI configuration to another installation | an EXISTING ERPLibre here or on a host of `~/.ssh/config`; merges into what it holds, never overwrites |

**Apertus does not add an eighth.** Its entry sits one level up, in
`Assistant › IA`, in the same **Direct model** section as `LLM servers`, and
what it addresses is the reason. Everything in this package speaks to a server
that is ALREADY listening; the Apertus entry installs the engine and the
weights that make one listen — here, on a QEMU domain, or on a host of
`~/.ssh/config` — then hands the result back through the ordinary path: probe,
then keep, the same writer and the same section as any other server. The one
thing it keeps of its own is an installation progress, and it keeps it in
`~/.erplibre/apertus_install.json`, outside the repository, because a progress
record names its machine. Which model, which engine, what it costs in memory,
and what is not official in that path:
[../../../doc/APERTUS.md](../../../doc/APERTUS.md).

Entries are picked by number, the catalogue by LETTER. A second numbered list
right after a numbered menu invites retyping a menu entry, and this repository
has already paid for that once. A digit is still accepted there as a rank,
because the finger has just typed one.

A third-party destination has to be **retyped** before the first send —
once per session, and for that destination only. A keystroke on "y" is given
by reflex; copying the address makes you look at where the text goes.

`chat.py` keeps the history in memory and opens no file; the MENU writes each
turn as it lands under `~/.erplibre/assistant/sessions/`, in 0600 files (see
"Conversations are kept, and resumed"), which the header says before the first
question. `/save` exports a Markdown copy of the conversation. Every command
carries a leading slash and no bare number is one: a question pasted over
several lines becomes that many turns, and a pasted line reading `0` would
otherwise trigger a menu entry.

## Finding a server that is not here

Five sources answer "where should I look": the loopback, the QEMU domains of
this machine, the hosts of `~/.ssh/config`, the tunnels those hosts declare,
and a swept `/24`. Three of them are INJECTED — enumerating libvirt domains,
resolving an SSH alias, and reading the redirections it declares already exist
as methods of the CLI class, which this package may not import.

A declared tunnel is a target, and it is HERE. A service behind a firewall
that only passes the ssh port opens nothing visible from outside: it answers
on the loopback, at the local end of a `LocalForward`. Probing only the remote
host name of an alias therefore reports empty a host that serves models. The
port cannot be guessed either — no list holds a number the operator chose — so
it is read where ssh resolves it. Reading it requires the resolver that KEEPS
repetitions: the one that keeps a single value per keyword suits
`identityfile`, whose first entry is the one that counts, and it silently
reduces three declared tunnels to one. A declared tunnel whose local port is
closed is not an absent server but a tunnel to mount, and it is offered as
such; nothing is launched without a yes. A server kept through a tunnel is
classed by where the tunnel LEADS — the HostName ssh resolves for its alias,
and the forwarded host when it is not that machine's own loopback — and the
worse of the two wins; its local end is always the loopback, and classing that
would spare a third party its retype. Behind ProxyJump, every hop is crossed
before that HostName, which is then reached from the last hop: each hop, by
its own resolved HostName, enters the worst class too. An end that does not
resolve, and a path with a ProxyCommand that nothing can read, count as a
third party (`discover.hosting_du_tunnel`). The loopback server offered when
the registry is empty, and one added by hand on the loopback, are classed the
same way when a declared tunnel binds their port; the first only once the
tunnels have been read by a search, since reading them runs one `ssh -G` per
alias and the server in use is computed while a screen is drawn.

A server often lives on a network this machine does not CARRY, reachable
through the gateway: when the CLI runs inside a virtual machine, the "local
network" it sees is the hypervisor's. Two sources answer that — a typed CIDR,
and the networks read over SSH on another machine then swept from here. The
neighbour table cannot: it is link-local, so a routed host never appears in
it.

Anything wider than a `/24` is refused, and the refusal happens BEFORE
enumeration — measuring a `/8` by materialising it would cost sixteen million
addresses. The pool is sized by WAVE COUNT and never by core count: these
threads wait on the network. And the connection timeout is the one setting
here that manufactures FALSE NEGATIVES — a host reachable in one millisecond
when idle is missed at five hundredths under a thousand simultaneous
connections, so it does not follow from measured latency.

## The gpt catalogue

A gpt is one Markdown file: YAML front-matter, a system prompt, and a declared
READ-ONLY context. Nothing in it runs on the model's behalf.

Its requirements are matched against what the server announces, and one rule
governs the display: UNKNOWN NEVER GREYS OUT. Only a requirement contradicted
by a field actually read from the server does — greying on the unknown would
empty the catalogue in front of a server that announces nothing, which is to
say in front of most of them. An estimated value never greys either.

`yaml.safe_load` is no validator, and that shapes the loader. Front-matter
that is a list returns a list, a scalar returns a string, an empty file
returns nothing, and a REPEATED key resolves silently to the last — so two
`requires` blocks changed a gpt's safety class without a word. Hence a type
check and a re-read of the raw text.

A gpt from outside the repository is forced to loopback and may declare no
command at all: a file nobody reviewed is configuration, not data.

## What a declared context may read

The deny list comes first and resolves the REAL path: neither "tracked by
git" nor "ignored by git" is a usable gate, since `private/` is partly tracked
and `tasks/` is in no ignore file. A symlink is therefore resolved before it
is compared.

A command is an argv, never an interpreter string, and it is checked against
an allowlist that lives in the repository. Substitution of a typed input
happens BEFORE that check, never after: validating a template and then
injecting a value would validate what is not run.

Every assembled byte passes the repository's detector — and the honest limit
is stated rather than hidden. It recognises addresses, e-mails and account
paths. It does NOT recognise names, unless a list enumerates them, and that
list does not usually exist. An absence of findings therefore proves nothing
about names, and a send to a third party is REFUSED in that case even with no
finding at all.

## Where a server is written, and what is not

Writing goes through `config_file.set_config_value()`, and through it alone.
Of the three files the read merges, it is the only one that is gitignored:

| Path | Status |
|------|--------|
| `script/todo/todo.json` | tracked, follows the repository upstream |
| `private/todo/todo_override.json` | not ignored — committable, and public on a fork made public |
| `private/todo/todo_override_private.json` | gitignored — where a server is written |

`set_config_value()` merges instead of overwriting, and writes atomically: a
temporary created 0600 in the same directory, then `os.replace`. One section
is written, under the key path `assistant › servers`, seven fields per
server, every one of them chosen by you or read from the server you pointed
at. The handle is not written: it is reassigned by rank at load, and a rank
frozen on disk would outlive the deletion of a neighbour.

Nothing else is written — **no scan report, no liveness table, no negative
result, no timestamped log**. The list of who answered among the 254
addresses of a `/24` describes machines nobody designated, where a retained
server designates exactly one, on purpose.

## What a family accepts is not what another accepts

Thirteen families are recognised and only five install **and** remove over
HTTP. Two install without removing — their weights live in a directory the
server does not expose. Six do neither: their model is chosen when the process
starts, or dropped in a directory by hand. The table in `models.py`
carries that, and a family that offers nothing says so with its reason rather
than being offered a button that answers 404.

Installing is the **only** write in a package that is read-only everywhere
else, and it is reached only by an explicit menu choice. None of its paths
appears in the discovery plan, which stays GET-only — a sweep must be able
neither to load a model nor to spend a token — and a test pins it.

## What travels to another installation, and what never does

`Assistant › IA › LLM › [7] Copy this AI configuration to another installation`
writes into an ERPLibre that is ALREADY there, on this machine or on a host of
`~/.ssh/config`; putting a new one down is `Execute › Deploy › [1]`. Nothing
is written before four refusals: a local target that is this very
installation, a target the probe identifies as this same directory on this
machine — a `~/.ssh/config` alias that leads back here —, a target that is not
ready — no ERPLibre, one whose install has not finished (`.venv.erplibre`
missing), one too old to write its configuration (the configuration writer
appears in 1.8.0), or a probe that read nothing — and a path not retyped in
full.

The identity the probe prints has three pieces: the machine's `machine-id`
(`/etc/machine-id`, else the dbus one), the `boot_id` of the current boot, and
the device and inode of the target directory. The refusal needs all three,
equal to those here: a VM cloned without regenerating its `machine-id` carries
an identical one but not the same `boot_id`, and a container shares its host's
`boot_id` but not its `machine-id`. A missing piece — a host without a
`machine-id`, a system without a `boot_id` — proves nothing and refuses
nothing. Deploying a new ERPLibre does not need it: it requires a free path,
which no existing installation, this one included, is.

The question is asked once, and answering it granularly gives one number per
item: one per known server, then the Claude Code commands, then the
forbidden-names list. A single number that cannot be read cancels the whole
answer, and nothing is sent.

One line per server rather than one for the list: the hosting class is per
server and changes meaning across machines — a `loopback` entry moved
elsewhere addresses the target's own loopback.

**Nothing the target holds is lost; every item merges.**

- The servers merge ON the target, in one program that reads, compares and
  writes. The target's entries stay as they are and first, fields this
  version does not know included; an incoming server is added only when its
  identity — host without case, port, software, model — is in neither the
  target's private file nor its merged view, so a server declared in the
  target's `todo_override.json` does not appear twice. A private file that
  does not parse stops the write. The screen gives the counts, added and
  already there; no address of the target comes back here.
- The forbidden-names list becomes the union of both lists, the target's
  lines first, without blank line or duplicate.
- A Claude Code command is put down only when it is absent: a present one is
  its owner's, and `/commit` carries their identity. A `/commit` put down
  takes the git identity of the target account, read over there, name and
  email both, or keeps the template's example identity and says so. The
  screen names each one kept, and each template missing from an older target
  checkout. A local
  target does not offer this item: `~/.claude` there is the operator's own.

A failed item prints ⛔ with the last line of its error, which carries the
reason; an IP address on that line, such as the host an ssh failed to reach,
is masked. The servers' Python merge program and the git identity program of
`/commit` travel base64-encoded, so every block stays on a single line for
`sh -c`, whatever the login shell of the target account. The closing ✅ appears
only when every item was written; otherwise a ⚠ line says the copy is
incomplete.

The **Claude Code commands are not copied**. They are put down from the
target's own checkout, at the version it runs, and nothing of this machine's
`~/.claude` leaves.

The private configuration file is **never** copied whole: it also holds the
vault password and the VPN profiles. The payload is built key by key, travels
on **standard input** — an address on a command line is readable in a log and
in the process table — and is written over there by `set_config_value`, the
only authorised writer.

The forbidden-names list is the one item that moves client names onto another
machine. It is never taken by Everything and only travels when chosen by its
number. Its absence over there **refuses every send to a third party**, which
is a configuration gap and not a failure. When the target versions `private/`,
the union leaves an uncommitted change there.

## The machine's Claude Code sessions

A session open elsewhere already holds a piece of work, and asking it one
question without retyping that is worth the trip. It sits under
`Assistant › IA`, in the **Agents** section and not among the servers: a
session is a process addressed by identifier, a server is a host addressed by
port, and putting the two in one section would make two mental models share
the same digits.

That screen lists the harnesses this repository knows by name, and it never
hides one. Under Agents come those an adapter drives, Claude Code, Open Code
and Aider: one whose binary is missing keeps its number, greyed, with what is
missing said on the same line. The others are listed under `Other
harnesses…`: an installed one is launched as is, in this terminal at the
root of the repository, since no screen reads its sessions; a missing one
offers its install.

Aider has no session directory: it writes its history in the repository it
runs in, which `.gitignore` keeps out of the index. Its screen launches it,
asks it a question in `ask` mode, which edits nothing, and reads the end of
that history. It talks to the server in use in `LLM servers`, through
`--openai-api-base` and an `openai/` model, with the key of that server's
own vault entry passed through the environment, never through argv, and
set so that a key in `~/.env` cannot replace it. Nothing leaves for a server
that runs no model, and a third party is retyped at EVERY launch: Aider
sends a map of the repository's files, not only what is typed. Without a
chosen server, it uses its own configuration after a yes, since that may be
a cloud provider. Every launch passes `--no-auto-commits`, Aider's own
messages not following this repository's convention, and
`--git-commit-verify`, so that a `/commit` typed in Aider goes through the
repository's hooks. A first Ctrl+C reaches Aider alone, which stops the
answer in progress.

`Installation › Install a harness…` installs any of them but Gemini CLI,
whose only install is `npm -g` and whose directory varies with the Node
install. Claude Code and opencode use the installers a VM deployment uses;
the four others use their official installers, read in their documentation
and their install script but not yet run by this repository, which the
install screen says before showing the command and asking for a yes.

Two hazards had to be measured before offering it. A pid does not prove a
session lives — pids are recycled, so liveness needs the pid AND the process's
start time. And the tool does not REFUSE to resume a session a terminal holds,
its guard skipping interactive holders; two writers then split the transcript
and one branch is orphaned. A copy is branched by default, and writing into a
held session requires retyping the holder's pid.

The privacy boundary is the one the system already drew. The registry is
world-readable, so pid, directory, name and identifier are no secret there.
Transcripts are not: only two STRUCTURAL fields come out of them — the working
directory and the git branch — never a title, a prompt or a message. The
working directory is read there rather than derived from the containing
directory's name, because that transformation turns separators, dots and
underscores all into dashes and so cannot be inverted.

## What an agent costs, and what it carries

Three sources answer that, and they are not worth the same. The screen says
which one each figure comes from, because a table that mixes a measurement
with an approximation makes the wrong component look guilty.

**The disk already knows almost everything.** Every transcript carries a
`cost-state` line — cost in dollars, wall-clock, API and tool durations, lines
of code — and every assistant message carries its own token `usage`. Nothing
to install, nothing to switch on, no trace left behind. But those cost lines
are NOT monotonic: a compaction resets the counter, and one transcript carries
several segments whose fields do not compose. The last one is kept, and the
screen says it is a segment.

**What the disk does not know** is WHICH tool, how often, and for how long
each. `totalToolDuration` is an aggregate: it says nineteen minutes without
ever saying that one tool takes three quarters of it. A hook set says it, one
line per call — and no hook event carries a duration, so two events are
written, before and after, and their call identifier stitches them. A call
whose after is missing stays UNPAIRED rather than being given an invented
duration.

**A hook must never fail the call it observes.** A non-zero exit on
`PreToolUse` BLOCKS the tool call, so the script is wrapped end to end and
exits zero whatever happens. It imports nothing from the repository either: it
runs hundreds of times per session, in a fresh interpreter each time.

Neither the command nor the tool's response is written. The log counts calls;
it does not keep what they say. That holds even where the display boundary was
lifted — what is never written does not have to be protected later.

## What a session carries

A delta is not a state, and that is the trap of this whole area. Several
records are re-emitted mid-session and carry only what changed: reading the
last occurrence gives one instruction file where seven are loaded, and one
skill where thirty-nine are. Each is corrected according to its shape —
instructions accumulate by path, a skill listing keeps its initial entry — and
the one whose semantics cannot be determined is never totalled at all.

The package's old rule, "structure yes, message content no", no longer
suffices: a transcript now carries the full text of the instruction files, of
the skills, the system prompt and a hook's raw output, none of which is a
message. The operative form: **a path, a name, a count, a size or a duration;
never a field whose value is unbounded free text.**

An environment is read but not copied out. The kernel already reserves
`/proc/<pid>/environ` to the owner of the process, and a screen that prints a
value in clear breaks a boundary nobody had to write. A value is shown only if
its name is on a closed list AND its value has that name's expected shape; the
rest shows its shape. The pattern-based redaction used elsewhere in the
repository does not fit here — it only recognises `NAME=value` glued together,
and in an aligned two-column table it lets almost everything through.

## A second harness answers a different question

Open Code sits beside Claude Code in the menu, and the two look alike enough to
mislead. Three differences decide the shape of its screen, and each was
measured against the tool rather than assumed.

**Its listing is scoped to the CURRENT DIRECTORY.** `claude agents` answers
"what runs on this machine"; `opencode session list` answers "what happened
HERE", and no flag widens it. The screen therefore states its scope and prints
the directory before listing anything — otherwise it would announce "no
session" to someone who has twenty in the folder next door.

**A session's title is GENERATED by the model** from the conversation. It has
the shape of a structural field and is not one, so it never leaves the
adapter — the same rule that keeps a Claude Code session's title off screen.
What situates a session without quoting it is its identifier and its date; the
directory column is dropped, since it repeats the one the header just printed.

**Two sources answer, and they do not weigh the same.** The SQLite base the
tool keeps carries everything — cost, tokens, cache, lines touched, model,
agent, dates — in a read of under a millisecond, over EVERY session. The two
CLI commands take close to two seconds for less, and one of them truncates. So
the base is read first and the CLI is the fallback, its schema being a third
party's and promised stable by nobody. The screen names which one answered,
because only the base can leave the current directory.

**That same file holds secrets, and that is what bounds the read.** It keeps
the account's access and refresh tokens, its address, and the prompts typed by
the user. One table is therefore named, its columns are listed one by one, the
handle is read-only, and a test refuses any other table or any authenticating
column. `immutable=1` is refused too: it ignores the write-ahead log, which
runs to megabytes here, and returns ZERO rows on a populated base — a wrong
answer rather than an error, which is the worse of the two.

**Only reading is declared.** `opencode run` writes into the working tree
without asking — a three-word instruction is enough to have a file created —
so a menu entry called "free question" would be a trap. It stays at the CLI,
where one goes on purpose, as do `delete`, `uninstall` and `upgrade`.

Two output shapes trap the decoding, and the screen names the culprit rather
than blaming itself. An EMPTY listing is not `[]`, so decoding it raises; and
`export` truncates its own output past roughly 60 kB, exiting before its
buffer is flushed — three runs of the same export return three sizes, all cut
mid-string. The screen says Open Code cut its output, which is what a reader
needs to stop looking for a defect here.

The live telemetry screen shows both harnesses in one table, each row marked by
its harness icon. What Open Code does not measure — turns, context and its
slope, API and tool durations — shows a DASH and never a zero: a zero column
reads "measured, and nil", which is false and stops the reader looking for what
the other harness does give. The summary line keeps the two apart rather than
folding them into one total, Claude Code's cost being read from a cost-state
that a compaction resets while Open Code's is a stable database field.

**Time spent is not time elapsed, and the table shows the first.** A session's
clock counts everything that passed, including the hours nobody was watching —
it reports hundreds of hours as soon as a session stays open for days. The
attention column sums the gaps between hook events instead, each gap capped by
an inactivity threshold this package chooses and names. Nothing is collected
for it: the hook log already carries the instant of every event. Without hooks
installed the column shows a dash, never a zero, a zero saying "this session
did no work" where the truth is "nothing is measured".

**The time series was on disk all along.** Every assistant message carries its
instant and its model — present on all ten thousand sampled. Tokens per day and
per model therefore come from summing messages, not from reading a
`cost-state`: no compaction resets them, no segment is lost, and they add up
across sessions without the reserve that weighs on cost. The day is read in UTC
as the transcript writes it; converting to local time would move messages from
one day to another depending on who is looking.

**A tool call ends in one of four ways, and the screen tells them apart.** It
finished, it failed, it was interrupted, or nothing ever closed it. One count
for all four gave a figure no gesture answers: a failure is corrected, an
interruption is relaunched, and an unclosed call says nothing at all. The
`PostToolUseFailure` event carries the difference in `is_interrupt`.

**The duration is the one the tool measured, not the gap between two
instants.** That gap INCLUDES the time spent in front of a permission prompt,
so a call approved after four minutes read as a four-minute call and inflated
the per-tool median. The closing event carries `duration_ms`; the gap remains
only as a fallback for a binary that does not. Both fields are integers, and a
string-only filter dropped them silently — the same defect the neighbouring
module already paid for on a hook's exit code.

**The bottom panel switches rather than stacks.** A terminal has no room for
three tables, and stacking them would leave four lines each. The `v` key
cycles: per tool, which answers "which one is slow", and the stream of the
latest calls, which answers "why has it been stuck for two minutes". Neither
shows any content — a tool name, a duration, an ending. The outcome column
stays empty for a finished call, the ordinary case that has nothing to report,
and the three bad endings name themselves in the singular: a row describes one
call, where the per-tool table counts many.

**The screen acts, and says what it may not do.** A third panel lists the
detached agents running right now — live AND detached, because the fleet joins
two sources: the registry says what RUNS, a sweep of the transcripts says what
RESUMES, and a dormant session comes out of it with neither kind nor process.
Offering it would propose `stop` on a file, and the tool answers "No job
matching" with a NULL exit code, so nothing would look like it failed.

`n` starts an agent, its prompt read on standard input and never in the argv,
where `/proc/<pid>/cmdline` exposes it to every account. `s` stops the
highlighted one — its conversation is kept, so nothing to confirm. `a` attaches
and therefore CLOSES the screen: `claude attach` takes the terminal and cannot
share it. A key pressed in another panel does nothing, rather than acting on a
highlighted row nobody can see.

**The stream shows the command, and nothing was collected for it.** "Bash ·
1.2 s · failure" says that something failed without saying what. The hook log
keeps `tool_use_id` and nothing else of the call — no command, no answer —
because writing `tool_input` there would put every shell command on disk for
fourteen days, which is keeping and not showing. The command is read back from
the TRANSCRIPT, where Claude Code had already written it, at the moment
someone asks. Three hundredths of a second per lookup in thirty megabytes: the
substring pre-filter does the work.

An added trap, and it hides a third of the calls: a tool launched by a
SUBAGENT is written in the subagent's own file, under the session directory,
while the hook announces it under the PARENT session's identifier. Both places
are searched, the main transcript first.

A detail pane opens on the highlighted call and shows the command with its
output. It is the only pane of the package that displays content, so it says
so, in the first line rather than the last — a long output would push the
warning off screen.

**The tables fit the terminal, because they were measured against it.** The
columns had piled up one per feature without anyone checking the width: twelve
of them wanted 124 characters, and the stream 95 of which 55 for the command
alone. An eighty-column terminal — the commonest default — showed neither.
Nothing was broken, Textual scrolls; but a dashboard you have to scroll no
longer reads at a glance.

Two fixes, both measured. The command column takes WHAT IS LEFT rather than a
fixed sixty, so it neither overflows a narrow terminal nor wastes a wide one.
And the session table shows only the columns that fit, in order of importance
— which session, which project, what it costs, how full its context is —
rebuilding them only when the count changes, since redoing them every two
seconds would reset the cursor under the reader's fingers. A project name is
cut on the LEFT: a family of repositories shares its prefix and differs by
what follows.

**Two gestures cost something, and the gap between their guards is the point.**
`l` restarts the highlighted agent on the current binary — the work in progress
is cut, so a yes is asked, but the conversation survives and that is what sets
it apart. `x` deletes the session AND its worktree, and nothing brings it back:
the whole identifier is retyped, the long one and not the eight characters. A
tap on "y" is given by reflex; copying thirty-six characters makes you look at
what you are destroying. Both act with the SHORT identifier, the only one the
subcommands accept — the retyping is a guard, not an argument.

**An agent's raw output goes to the terminal, because it is not text.**
`claude logs` prints a SCREEN and not a log: hundreds of escape sequences,
carriage returns, no line feed at all, and absolute cursor positions. Stripping
the codes yields one unreadable line, so no table panel can render it. `j`
suspends the application for as long as the tool paints, then a line asks for
Enter to come back. What appears there is content — the conversation, the
commands, what was read — and that same line says so. Nothing is kept: the
output is never captured, so there is not even a copy that could be written.

**A footer lies by omission, so one key leads to all the others.** The footer
fits on one line and truncates on the right: on an eighty-column terminal —
the width of a window nobody widened — four keys out of eleven fell off,
including the two that destroy. Nothing on screen said they existed. `h` opens
the whole list in sentences, and a number there acts on the highlighted row for
anyone who would rather not learn them. The footer, the panel and the numbers
read the SAME table, because it was the copy that left four keys mentioned
nowhere; a test keeps `h` inside eighty columns whatever is added later.

The panel is MODAL, for the same reason it exists. Stacked under the tables it
needed six more lines than a twenty-four-row terminal offers, so its last three
entries — including the two that destroy — fell below the fold with nothing to
signal it. What it hides is derived from what is on screen rather than listed,
and a test keeps its sixteen lines inside eighty by twenty-four.

**The screen reads on a thread, and the figure that decided it is a tail.** A
tick folds nineteen transcripts, the hook log, the Open Code database and the
fleet: 230 ms median, 408 ms worst, a fifth of the two-second step during which
no keystroke was seen. The average was not what settled it — listing agents is
a subprocess with a fifteen-second timeout, and a silent tool froze the screen
for that long, "q" included. The reading crosses the thread as a plain value
sharing nothing; only the event loop touches a widget. A generation number
discards the reading of a thread still working on the world before "r", and a
tick landing while one is in flight is SKIPPED rather than queued — a queue on
a slow machine grows without any tick ever showing the state of the moment.
Measured after: 1.4 ms worst on the loop.

**The stream's column shows what situates, never what was said.** A call
carries a shell command, a path, a URL — or free text: the prompt given to a
subagent, a search pattern. The first three fit a table row without revealing
anything of the conversation; the last does not, and a `Task` call, having no
command, used to spread its whole prompt across a column that declares it
shows no content. It now says "content", and the detail pane — which warns —
is where that is read. A URL loses what authenticates it, here as in the MCP
module: the boundary that was relaxed covers CONTENT, never secrets.

**Everything that comes from a cost-state falls silent when none was read.**
Nine of the eighteen transcripts on an ordinary machine carry none — an
interrupted session, an older version, a fresh one. Cost already said so with
a dash; the durations and the lines touched, which come from the same record,
were showing "0 ms" and "+0/−0", which reads "measured, and nil".

## The modules

| File | What it owns |
|------|--------------|
| `__init__.py` | the two rules that govern everything below |
| `fingerprint.py` | who answers on a port: the ladder, and its transport |
| `capabilities.py` | what a server announces it can do, in three tiers of honesty, and matching a requirement against it |
| `servers.py` | the retained servers: opaque handles, reading and writing |
| `backends.py` | speaking to one destination: an HTTP server, or the `claude` CLI |
| `chat.py` | the turns of a conversation, and the commands that drive it |
| `discover.py` | which (host, port) pairs are worth a fingerprint, and the knock |
| `mesure.py` | what a turn cost, and the line it writes under `private/` |
| `perf_tui.py` | the live screen: the turns table, the stream, the input |
| `sessions.py` | conversations kept under `~/.erplibre`, and resumed |
| `panorama.py` | the survey of open models and engines, and how old the survey is |
| `apertus.py` | installing Apertus: which steps, in which order, on which machine |
| `apertus_state.py` | how far each machine's Apertus install went, kept under `~/.erplibre` |
| `agents/specialistes.py` | the specialised agents declared here, and what each is trusted with |
| `agents/fond.py` | agents run detached: what is running, what came back, what is gone |
| `gpt.py` | the catalogue: loading, refusing, and never crashing the menu |
| `context.py` | what a declared context may read, and what the gate allows |
| `claude_sessions.py` | the machine's Claude Code sessions: which live, which resume |
| `models.py` | installing and removing a model: the only write to a model server |
| `transfert.py` | what this AI configuration becomes on another installation: the payload and the blocks that write it |
| `harness/registre.py` | which agent harnesses this machine carries, and what is missing from the others |
| `harness/claude.py` | the argv of a detached agent's five subcommands, and what each one costs |
| `harness/opencode.py` | Open Code's sessions and their cost, read only, and the three shapes its output takes |
| `harness/aider.py` | Aider's command lines, its question file, and its history |
| `agents/detail.py` | a tool call's command and answer, read back from the transcript and never collected |
| `agents/statistiques.py` | what a transcript says of a session: tokens, cost, durations, context |
| `agents/tui.py` | the live screen, refreshed without re-reading what it already folded |
| `agents/journal.py` | the tool-call log: one line per event, and their pairing into durations |
| `agents/hooks/evenement.py` | the hook that writes an event, and must never fail the call |
| `agents/pose.py` | installing and removing the hooks, at either of the two places |
| `agents/disque.py` | what Claude Code occupies, per directory and per session |
| `agents/mcp.py` | the MCP servers: what is declared here, and what must be asked for |
| `agents/contexte.py` | what a session loaded: model, machine, instructions, skills |
| `agents/environnement.py` | a process's environment, read without copying it out |
| `../assistant_menu.py` | the mixin: asking and displaying, outside the package |

None of these modules imports `todo.py`, which costs close to a second and
prints on its way in. The menu mixin is what wires them onto the CLI, and a
subprocess test in `test_assistant_menu.py` fails the day one of them
reaches for it.

## Tests

```bash
make test_unit_file F=test/test_assistant_fingerprint.py
PYTHONPATH=. ./.venv.erplibre/bin/python test/test_assistant_servers.py
for f in test/test_assistant_*.py; do
  PYTHONPATH=. ./.venv.erplibre/bin/python "$f"
done
```