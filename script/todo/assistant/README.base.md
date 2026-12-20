<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->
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

<!-- [fr] -->
# L'assistant LLM — qui répond, et ce qu'on a le droit de lui dire

`script/todo/assistant/` est ce que lance `Assistant › IA › LLM` : il reconnaît le
serveur de modèle qui écoute sur un port, lit ce que ce serveur annonce
savoir faire, garde ceux qu'on a choisis, et tient la conversation.

## Un port dit où frapper, jamais qui répond

C'est la seule chose à comprendre avant de lire une ligne du code. Le port
8080 héberge llama.cpp, LocalAI **et** Open WebUI ; le port 5000 héberge
text-generation-webui **et** TabbyAPI ; `/v1/models` est servi par douze des
treize familles. Un port ouvre donc la question — il n'y répond jamais.

L'identité se lit dans le **corps** d'une réponse, par une échelle de quatorze
étages sur douze ports, arrêt au premier accord. L'ordre de cette échelle
porte tout le raisonnement. LocalAI réémet l'API native d'Ollama **en
entier** — `/api/tags`, `/api/show`, `/api/ps`, `/api/version` — jusqu'à la
chaîne `Ollama is running` sur `/`. Les points de terminaison qui ressemblent
à ceux d'Ollama n'identifient donc pas Ollama. LocalAI s'écarte le
**premier**, par `GET /readyz`, qu'Ollama ne possède pas et où il rend 404 ;
l'étage Ollama n'est atteignable que parce que cet écart a déjà eu lieu.
Déplacer l'étage LocalAI plus bas nomme « ollama » toutes les machines
LocalAI.

`identify()` est pure — elle ne reçoit que des octets déjà lus — donc l'ordre
de l'échelle se vérifie sans ouvrir une socket. `collect()` ne fait que le
transport, et n'émet que des GET, sans corps et sans en-tête
`Authorization` : un balayage ne doit pouvoir ni charger un modèle, ni
dépenser un jeton.

## Annoncer un modèle n'est pas le servir

Un catalogue dit ce qu'un serveur SAIT faire tourner ; il ne dit pas ce qu'il
tient en mémoire. Un moteur réparti annonce des centaines de modèles et n'en
garde qu'un chargé à la fois, donc retenir le premier du catalogue ouvre une
conversation dont chaque question rend un refus — et le refus n'arrive
qu'APRÈS la première question. `Fingerprint` porte donc `models` et `served`
séparément, et un `served` VIDE se lit « le serveur ne le dit pas », jamais
« rien n'est servable » : presque aucun n'expose de point de terminaison qui
réponde à la question, et prendre leur silence pour un refus les rendrait
tous inutilisables.

Ce qui est chargé change pendant qu'on s'en sert, donc la question se repose
à l'ouverture d'une conversation et non une fois pour toutes. Cette lecture
frappe UN chemin, et seulement chez le logiciel qui distingue les deux.
`/model` choisit un autre modèle sur le même serveur — `/model <texte>`
filtre, parce qu'une liste de plusieurs centaines ne se choisit pas à l'œil.

## Ce qu'un tour coûte, et où cela va

La réponse arrive EN FLUX, jeton par jeton, et c'est ce qui rend le délai du
premier jeton observable — la seule mesure qui sépare un serveur lent d'un
modèle lent, et qu'aucun relevé pris après coup ne retrouve. Un pied de ligne
clôt chaque réponse avec sa durée, ses comptes de jetons, son débit et ce
délai.

Deux de ces nombres viennent d'ICI et deux viennent du SERVEUR, et cette
différence décide de ce qu'on a le droit d'afficher. La durée et le délai du
premier jeton se lisent à l'horloge de cette machine et existent toujours. Les
comptes de jetons viennent du serveur, qui ne les envoie pas toujours : un flux
ne les porte que si l'option les a demandés, et tous les logiciels ne
l'honorent pas. Un compte absent est INCONNU et s'affiche en tiret, jamais en
zéro — un zéro se lirait comme un serveur à l'arrêt juste après qu'il a
répondu.

`/tui` ouvre l'écran vivant : le tableau des durées, la conversation
elle-même — les questions ET les réponses, celle du moment se remplissant à
mesure — et une saisie pour poser la suivante. La génération tourne sur un
FIL, jamais sur la boucle d'événements — une génération dure des minutes, et
sur la boucle l'écran gèle entier, touches comprises, sans que rien ne dise
qu'il est vivant. Pendant qu'une réponse arrive, l'écran compte les FRAGMENTS
et les caractères, qu'il observe lui-même ; le compte de jetons et le débit ne
paraissent qu'une fois que le serveur les a envoyés.

Ses raccourcis évitent les lettres nues, et ce n'est pas un goût : la saisie
garde le focus pendant toute la vie de l'écran, puisque c'est de là qu'on pose
ses questions, donc une lettre nue s'écrit dans le champ au lieu d'atteindre
son action — et le raccourci passe pour mort sans que rien ne le signale.
`escape` rend la main, `ctrl+t` replie les durées, `f2` ouvre les réglages,
`ctrl+c` sort.

`f2` garde ce qu'on choisit dans les préférences de l'utilisateur, jamais dans
le dépôt : le thème parmi ceux que livre Textual, une couleur pour les
questions et une pour les réponses — un rôle du thème ou un hexadécimal
saisi, pour qu'une teinte choisie sur fond sombre ne disparaisse pas sur fond
clair — les colonnes de durées à montrer, l'heure de chaque tour, et
l'affichage du RAISONNEMENT d'un modèle qui réfléchit. Ces jetons-là sont
comptés et payés dans les jetons de réponse tout en restant invisibles : une
réponse courte peut coûter dix fois sa longueur, et le débit décrit alors un
travail que rien à l'écran ne justifie.

Chaque tour ajoute aussi une ligne à un journal JSONL mensuel sous
`private/` : durées, comptes, modèle servi, outil, raison de fin. Il ne porte
AUCUN texte d'échange — une empreinte courte de la question y regroupe les
répétitions — et `private/` devient public avec un fork public.

## Les conversations sont gardées, et se reprennent

L'échange lui-même s'écrit AU FIL, un tour par ligne, sous
`~/.erplibre/assistant/sessions/` — hors du dépôt, le dossier en 0700 et les
fichiers en 0600, parce que `~/.erplibre` est lisible par tous les comptes de
la machine et qu'une conversation porte ce qu'on y a tapé. N'écrire qu'à la
sortie n'écrit presque jamais : une conversation se termine rarement par la
porte — on ferme le terminal, on perd la connexion, on interrompt.

Le nom d'une séance porte la DATE et un identifiant. La date pour que la liste
se trie et se lise ; l'identifiant pour que deux séances ne se marchent jamais
dessus — un nom tiré du seul nombre de tours, ce que faisait l'export, écrase
en silence toute conversation de la même longueur.

« Question libre » ouvre donc sur les séances gardées, la plus récente
d'abord, chacune montrée par sa date, son modèle et la QUESTION qui l'a
ouverte : une date et un modèle ne distinguent pas deux conversations du même
après-midi. Reprendre recharge les tours dans l'historique — le modèle reçoit
au tour suivant ce qu'il aurait reçu sans l'interruption — et la suite
s'ajoute au MÊME fichier, contre le serveur et le modèle que cette séance a
notés quand le registre les connaît encore. `/new`, `/model` et Ctrl+N vident
l'historique ET ouvrent une séance neuve dans le même dossier : laissés dans
le même fichier, les tours écartés reviendraient avec les suivants à la
première reprise.

Une séance peut appartenir à un DOSSIER, et le dossier n'est rien qu'un nom
dont ses séances se réclament : rien ne le déclare, rien ne le crée, et le
départ de la dernière le fait disparaître — ce qui évite une seconde liste à
tenir d'accord avec la première. Ses défauts — serveur, modèle, outil — sont
ceux de sa séance la plus récente, si bien qu'une conversation NEUVE y garde
le modèle du fil sans qu'on le lui dise, et que rien qu'on tienne à jour ne
peut mentir à son sujet ; ouvrir un dossier ne change rien tant qu'aucune
conversation ne s'ouvre. Ranger AJOUTE une ligne au lieu de réécrire la
première : refaire le fichier perdrait les tours qu'un autre écrivain y ajoute
au même moment, et la dernière ligne fait foi.

TOUS les écrans écrivent, parce qu'ils parlent à la même conversation : la
boucle en ligne, l'écran des durées et le formulaire plein écran. Celui qui
ne le ferait pas couperait le fil à l'endroit exact où l'on a changé d'écran,
sans que rien ne le dise. Ce qui s'écrit est ce qui ENTRE dans l'historique
et rien d'autre : un tour en panne laisse sa question sur le disque sans
jamais la rendre, et une réponse coupée avant son premier mot n'est pas un
échange.

## Les outils qu'un agent déclare sont ceux qu'il reçoit

Un agent spécialisé déclare dans son en-tête les outils qu'on lui confie.
Honorer cet en-tête est ce qui le rend utile — et plusieurs y nomment
`Write`, `Edit` et `Bash`, donc l'appel peut écrire dans l'arbre de travail,
là où tout autre chemin de ce paquet impose la lecture seule par DRAPEAUX.

Ce droit se dit donc deux fois avant que rien ne parte : l'étiquette du menu
compte les agents qui écrivent avant qu'on entre, et la fiche de l'agent nomme
ses outils d'écriture avant qu'on pose la question. La liste de ce qui compte
comme une écriture est FERMÉE, si bien qu'un outil inconnu n'est pas réputé
inoffensif — il est seulement inconnu, et c'est pourquoi la liste complète des
outils paraît à côté de l'avertissement.

## Un agent détaché survit au menu

Un agent lancé en arrière-plan survit au menu qui l'a lancé : il n'a donc plus
de terminal où écrire, et sa sortie va dans un fichier tandis que ce qu'on
sait de lui au départ va dans un second, à côté. Deux fichiers parce que le
premier est écrit par le PROCESSUS et le second par le lanceur — les mêler
ferait écrire deux auteurs dans un fichier que l'un des deux tronque à
l'ouverture.

La SORTIE décide de l'état, le pid ne fait que deviner. Un identifiant de
processus se recycle, si bien qu'interroger celui d'un agent fini peut
désigner un inconnu bien vivant ; une sortie qui porte l'enveloppe complète
dit donc FINI quel que soit le pid, et le pid ne sert qu'à distinguer « pas
encore fini » de « parti sans rien rendre ». Ce dernier se dit ainsi plutôt
que de rester « en cours » pour toujours.

La question part sur l'entrée standard ici aussi : une ligne de commande se
lit par tout compte de la machine, et cela ne change pas parce que l'appel
dure plus longtemps.

## Une adresse ne devient jamais du texte de prompt

Un alias SSH, un nom d'hôte, une adresse IP, un nom de VM désignent des
machines qui ne s'annoncent nulle part ailleurs. Chaque serveur retenu porte
donc une **poignée** opaque — `server-1` — attribuée par son rang au
chargement, et c'est la seule forme qui a le droit de circuler : `redacted()`
rend `server-1 (ollama)`, et c'est cela qui peut atteindre une invite, un
argument de commande ou un fichier que le dépôt suit. L'hôte, le port et le
libellé servent à l'affichage du menu et à la configuration privée, et
s'arrêtent là.

La retenue est structurelle parce qu'elle ne **peut pas** être un filtre. Le
détecteur du dépôt reconnaît les adresses, les courriels et les chemins de
compte, et rend une liste vide devant un nom d'hôte, un alias SSH ou un nom
de base de données. Ce qu'aucun garde-fou ne voit passer ne doit pas être en
position de passer.

## Le menu

`Assistant › IA › LLM` porte sept entrées.

| Entrée | Ce qu'elle fait |
|--------|-----------------|
| Question libre | la conversation avec le serveur en usage, ou le repli distant quand aucun local n'a répondu |
| Outils gpt | le catalogue, les compatibles en tête, choisis par lettre |
| Serveurs connus | lister, choisir, ajouter à la main, supprimer |
| Chercher un serveur… | six sources, de la boucle locale à un réseau saisi |
| Fiche du serveur | ce que le serveur en usage annonce savoir faire |
| Modèles sur un serveur | poser ou retirer un modèle là où la famille le permet ; les présents se choisissent par lettre |
| Copier cette configuration IA vers une autre installation | un ERPLibre EXISTANT d'ici ou d'un hôte de `~/.ssh/config` ; fusionne avec ce qu'il porte, n'écrase jamais |

**Apertus n'en ajoute pas une huitième.** Son entrée est un cran au-dessus,
dans `Assistant › IA`, dans la même section **Modèle direct** que `Serveurs
LLM`, et ce qu'elle adresse en est la raison. Tout dans ce paquet parle à un
serveur qui écoute DÉJÀ ; l'entrée Apertus installe le moteur et les poids qui
font qu'un serveur écoute — ici, sur un domaine QEMU, ou sur un hôte de
`~/.ssh/config` — puis rend le résultat par le chemin ordinaire : sonder, puis
retenir, le même écrivain et la même section que n'importe quel autre serveur.
La seule chose qu'elle garde en propre est une progression d'installation, et
elle la garde dans `~/.erplibre/apertus_install.json`, hors du dépôt, parce
qu'une progression nomme sa machine. Quel modèle, quel moteur, ce que ça coûte
en mémoire, et ce qui n'est pas officiel dans ce chemin :
[../../../doc/APERTUS.fr.md](../../../doc/APERTUS.fr.md).

Les entrées se choisissent par numéro, le catalogue par LETTRE. Une seconde
liste numérotée juste après un menu numéroté invite à retaper une entrée de
menu, et ce dépôt l'a déjà payé une fois. Un chiffre y reste accepté comme
rang, parce que le doigt vient d'en taper un.

Une destination tierce doit être **retapée** avant le premier envoi — une
fois par session, et pour cette destination seulement. Une frappe sur « o »
se donne par réflexe ; recopier l'adresse oblige à regarder où part le
texte.

`chat.py` tient l'historique en mémoire et n'ouvre aucun fichier ; c'est le
MENU qui écrit chaque tour à mesure qu'il arrive sous
`~/.erplibre/assistant/sessions/`, en fichiers 0600 (voir « Les conversations
sont gardées, et se reprennent »), ce que l'en-tête dit avant la première
question. `/save` en exporte une copie en Markdown. Toute commande porte une
barre oblique initiale et aucun nombre nu n'en est une : une question collée
sur plusieurs lignes devient autant de tours, et une ligne collée valant `0`
déclencherait sinon une entrée de menu.

La découverte d'hôtes au-delà de la boucle locale — domaines QEMU,
`~/.ssh/config`, tunnels déclarés, balayage du `/24` local — repose sur cinq
sources, dont trois sont INJECTÉES : l'énumération des domaines libvirt, la
résolution d'un alias SSH et la lecture de ses redirections existent déjà
comme méthodes de la classe du CLI, que ce paquet n'a pas le droit
d'importer.

Un serveur vit souvent sur un réseau que cette machine ne PORTE pas, joignable
par la passerelle : quand le CLI tourne dans une machine virtuelle, le
« réseau local » qu'il voit est celui de l'hyperviseur. Deux sources y
répondent — un CIDR saisi, et les réseaux lus en SSH sur une autre machine
puis balayés d'ici. La table de voisinage, elle, ne peut pas : elle est
link-local, donc un hôte routé n'y figure jamais.

Plus large qu'un `/24` est refusé, et le refus précède l'énumération —
mesurer un `/8` en le matérialisant coûterait seize millions d'adresses. La
piscine se dimensionne par NOMBRE DE VAGUES et jamais par nombre de cœurs :
ces fils attendent le réseau. Et le délai de connexion est le seul réglage
d'ici qui fabrique des FAUX NÉGATIFS — un hôte joignable en une milliseconde
au repos se manque à cinq centièmes sous mille connexions simultanées, donc il
ne se déduit pas de la latence mesurée.

## Trouver un serveur qui n'est pas là

Cinq sources répondent à « où chercher » : la boucle locale, les domaines
QEMU de cette machine, les hôtes de `~/.ssh/config`, les tunnels que ces
hôtes déclarent, et un `/24` balayé. Trois d'entre elles sont INJECTÉES —
énumérer les domaines libvirt, résoudre un alias SSH et lire les
redirections qu'il déclare sont déjà des méthodes de la classe du CLI, que
ce paquet n'a pas le droit d'importer.

Un tunnel déclaré est une cible, et elle est ICI. Un service derrière un
pare-feu qui ne laisse passer que le port de ssh n'ouvre rien qui se voie du
dehors : il répond sur la boucle locale, au bout d'un `LocalForward`. Sonder
le seul nom d'hôte d'un alias annonce donc vide un hôte qui sert des modèles.
Le port ne se devine pas davantage — aucune liste ne contient un numéro que
l'utilisateur a choisi — d'où sa lecture là où ssh le résout. Cette lecture
exige le résolveur qui GARDE les répétitions : celui qui ne garde qu'une
valeur par mot-clé convient à `identityfile`, dont la première entrée est
celle qui compte, et il réduit en silence trois tunnels déclarés à un seul.
Un tunnel déclaré dont le port local est fermé n'est pas une absence de
serveur mais un tunnel à monter, et il est proposé comme tel ; rien n'est
lancé sans un oui. Un serveur gardé à travers un tunnel est classé par ce que
le tunnel JOINT — le HostName que ssh résout pour son alias, et l'hôte renvoyé
quand il n'est pas la boucle locale de cette machine-là — et le pire des deux
l'emporte ; son extrémité locale est toujours la boucle locale, et la classer
épargnerait sa retape à un tiers. Derrière ProxyJump, chaque saut est
traversé avant ce HostName, qui se joint alors depuis le dernier saut : chaque
saut, par son propre HostName résolu, entre lui aussi dans la pire classe. Une
extrémité qui ne se résout pas, et un chemin qui passe par un ProxyCommand que
rien ne sait lire, comptent pour un tiers (`discover.hosting_du_tunnel`). Le
serveur de la boucle locale offert quand le registre est vide, et celui
ajouté à la main sur la boucle locale, se classent de la même façon quand un
tunnel déclaré lie leur port ; le premier seulement une fois les tunnels lus
par une recherche, puisque les lire lance un `ssh -G` par alias et que le
serveur en usage se calcule pendant qu'un écran s'affiche.

Un serveur vit souvent sur un réseau que cette machine ne PORTE pas, joignable
par la passerelle : quand le CLI tourne dans une machine virtuelle, le
« réseau local » qu'il voit est celui de l'hyperviseur. Deux sources y
répondent — un CIDR saisi, et les réseaux lus en SSH sur une autre machine
puis balayés d'ici. La table de voisinage, elle, ne le peut pas : elle est
link-local, donc un hôte routé n'y paraît jamais.

Plus large qu'un `/24` est refusé, et le refus a lieu AVANT l'énumération —
mesurer un `/8` en le matérialisant coûterait seize millions d'adresses. La
réserve de fils se dimensionne au NOMBRE DE VAGUES et jamais au nombre de
cœurs : ces fils attendent le réseau. Et le délai de connexion est le seul
réglage d'ici qui fabrique des FAUX NÉGATIFS — un hôte joignable en une
milliseconde au repos se manque à cinq centièmes sous mille connexions
simultanées, donc il ne se déduit pas d'une latence mesurée.

## Le catalogue d'outils gpt

Un gpt est un fichier Markdown : en-tête YAML, invite système, contexte
READ-ONLY déclaré. Rien n'y s'exécute au nom du modèle.

Ses exigences sont confrontées à ce que le serveur annonce, et une règle
gouverne l'affichage : L'INCONNU NE GRISE JAMAIS. Seule une exigence
contredite par un champ réellement lu sur le serveur grise — griser sur
l'inconnu viderait le catalogue devant un serveur qui n'annonce rien,
c'est-à-dire devant la plupart. Une valeur estimée ne grise pas non plus.

`yaml.safe_load` n'est pas un validateur, et cela façonne le chargeur. Un
en-tête qui est une liste rend une liste, un scalaire rend une chaîne, un
fichier vide ne rend rien, et une clé RÉPÉTÉE est résolue en silence sur la
dernière — deux blocs `requires` changeaient donc la classe de sûreté d'un gpt
sans un mot. D'où un contrôle de type et une relecture du texte brut.

Un gpt hors du dépôt est forcé en boucle locale et ne peut déclarer aucune
commande : un fichier que personne n'a relu est de la configuration, pas une
donnée.

## Ce qu'un contexte déclaré a le droit de lire

La liste de refus passe la première et se résout sur le chemin RÉEL : ni
« suivi par git » ni « ignoré par git » n'est une porte utilisable, puisque
`private/` est partiellement suivi et que `tasks/` n'est dans aucun fichier
d'exclusion. Un lien symbolique est donc résolu avant d'être comparé.

Une commande est un argv, jamais une chaîne d'interpréteur, et elle est
confrontée à une liste d'autorisation qui vit dans le dépôt. La substitution
d'une entrée saisie précède ce contrôle, jamais l'inverse : vérifier un
gabarit puis y injecter une valeur vérifierait ce qu'on n'exécute pas.

Chaque octet assemblé passe par le détecteur du dépôt — et sa limite est dite
plutôt que cachée. Il reconnaît les adresses, les courriels et les chemins de
compte. Il ne reconnaît PAS les noms, sauf si une liste les énumère, et cette
liste n'existe pas d'ordinaire. Une absence de trouvaille ne prouve donc rien
sur les noms, et un envoi vers un tiers est REFUSÉ dans ce cas, même sans
aucune trouvaille.

## Où s'écrit un serveur, et ce qui ne s'écrit pas

L'écriture passe par `config_file.set_config_value()`, et par lui seul. Des
trois fichiers que la lecture fusionne, c'est le seul qui soit gitignored :

| Chemin | État |
|--------|------|
| `script/todo/todo.json` | suivi, il suit le dépôt en amont |
| `private/todo/todo_override.json` | non ignoré — commitable, et public sur un fork rendu public |
| `private/todo/todo_override_private.json` | gitignored — là où s'écrit un serveur |

`set_config_value()` fusionne au lieu d'écraser, et écrit atomiquement : un
temporaire créé en 0600 dans le même dossier, puis `os.replace`. Une seule
section est écrite, sous le chemin de clés « assistant › servers », sept
champs par serveur, tous fournis par l'utilisateur ou lus sur le serveur
qu'il a désigné. La poignée n'est pas écrite : elle se rattribue par le rang
au chargement, et un rang figé sur le disque survivrait à la suppression d'un
voisin.

Rien d'autre n'est écrit — **ni rapport de balayage, ni table de qui est
vivant, ni résultat négatif, ni journal horodaté**. La liste de qui a répondu
parmi les 254 adresses d'un `/24` décrit des machines que personne n'a
désignées, là où un serveur retenu en désigne une seule, volontairement.

## Ce qu'une famille accepte n'est pas ce qu'une autre accepte

Treize familles se reconnaissent et cinq seulement savent poser **et** retirer
en HTTP. Deux posent sans retirer — leurs poids vivent dans un répertoire que
le serveur n'expose pas. Six ne savent ni l'un ni l'autre : leur modèle se
choisit au lancement du processus, ou se dépose à la main. La
table de `models.py` porte cela, et une famille qui n'offre rien le dit avec sa
raison plutôt que de se voir proposer un bouton qui rendra 404.

La pose est la **seule** écriture d'un paquet en lecture seule partout
ailleurs, et on ne l'atteint que par un choix explicite du menu. Aucun de ses
chemins ne figure dans le plan de découverte, qui reste en GET seul — un
balayage ne doit pouvoir ni charger un modèle ni dépenser un jeton — et un test
le vérifie.

## Ce qui voyage vers une autre installation, et ce qui ne voyage jamais

`Assistant › IA › LLM › [7] Copier cette configuration IA vers une autre installation`
écrit dans un ERPLibre DÉJÀ là, sur cette machine ou sur un hôte de
`~/.ssh/config` ; en poser un neuf est l'affaire de
`Exécution › Déployer › [1]`. Rien ne s'écrit avant quatre refus : une cible
locale qui est cette installation même, une cible que la sonde identifie comme
ce même répertoire de cette machine — un alias de `~/.ssh/config` qui revient
ici —, une cible qui n'est pas prête — aucun ERPLibre, un ERPLibre dont
l'installation n'est pas finie (`.venv.erplibre` manquant), un ERPLibre trop
ancien pour écrire sa configuration (l'écrivain de configuration paraît en
1.8.0), ou une sonde qui n'a rien lu —, puis un chemin qui n'est pas retapé en
entier.

L'identité que la sonde imprime tient en trois pièces : le `machine-id` de la
machine (`/etc/machine-id`, sinon celui de dbus), le `boot_id` du démarrage en
cours, et le périphérique et l'inode du répertoire visé. Le refus exige les
trois, égales à celles d'ici : une VM clonée sans régénérer son `machine-id`
en porte un identique, mais pas le même `boot_id`, et un conteneur partage le
`boot_id` de son hôte mais pas son `machine-id`. Une pièce absente — un hôte
sans `machine-id`, un système sans `boot_id` — ne prouve rien et ne refuse
rien. Le déploiement d'un ERPLibre neuf n'en a pas besoin : il exige un chemin
libre, ce qu'aucune installation existante, celle d'ici comprise, n'est.

La question se pose une fois, et y répondre finement donne un numéro par
article : un par serveur connu, puis les commandes Claude Code, puis la liste
des noms interdits. Un seul numéro illisible annule toute la réponse, et rien
n'est envoyé.

Une ligne par serveur plutôt qu'une pour la liste : la classe d'hébergement est
par serveur et change de sens d'une machine à l'autre — une entrée `loopback`
déplacée ailleurs désigne la boucle locale de la cible.

**Rien de ce que la cible porte n'est perdu ; chaque article fusionne.**

- Les serveurs fusionnent CHEZ la cible, dans un seul programme qui lit,
  compare et écrit. Les entrées de la cible restent telles quelles et en
  tête, champs inconnus de cette version compris ; un serveur arrivant n'est
  ajouté que si son identité — hôte sans casse, port, logiciel, modèle —
  n'est ni dans le fichier privé de la cible ni dans sa vue fusionnée, si
  bien qu'un serveur déclaré dans le `todo_override.json` de la cible ne
  paraît pas deux fois. Un fichier privé illisible arrête l'écriture. L'écran
  donne les comptes, ajoutés et déjà là ; aucune adresse de la cible ne
  revient ici.
- La liste des noms interdits devient l'union des deux listes, les lignes de
  la cible d'abord, sans ligne vide ni doublon.
- Une commande Claude Code n'est posée que si elle est absente : une commande
  présente est celle de son propriétaire, et `/commit` y porte son identité.
  Un `/commit` posé prend l'identité git du compte de la cible, lue là-bas,
  nom et courriel tous deux, ou garde l'identité d'exemple du gabarit et le
  dit. L'écran nomme chaque commande gardée, et chaque gabarit absent d'un checkout
  plus ancien. Une cible locale n'offre pas cet article : `~/.claude` y est
  celui de l'opérateur lui-même.

Un article raté s'imprime ⛔, suivi de la dernière ligne de son erreur, qui
porte la raison ; une adresse IP sur cette ligne, comme celle de l'hôte qu'un
ssh n'a pas joint, y est masquée. Le programme Python de fusion des serveurs
et celui de l'identité git de `/commit` voyagent encodés en base64, si bien
que chaque bloc tient sur une seule ligne pour `sh -c`, quel que soit le shell
de connexion du compte de la cible. Le ✅ final ne paraît que si chaque article
a été écrit ; sinon une ligne ⚠ dit que la copie est incomplète.

Les **commandes Claude Code ne se copient pas**. Elles se posent depuis le
checkout de la cible, à la version qu'elle exécute, et rien du `~/.claude`
d'ici ne part.

Le fichier de configuration privé n'est **jamais** recopié en bloc : il porte
aussi le mot de passe du coffre et les profils VPN. La charge se bâtit clé par
clé, voyage sur l'**entrée standard** — une adresse en ligne de commande se lit
dans un journal comme dans la table des processus — et s'écrit là-bas par
`set_config_value`, le seul écrivain autorisé.

La liste des noms interdits est le seul article qui déplace des noms de
clients sur une autre machine. Elle n'est jamais prise par Tout et ne voyage
que choisie par son numéro. Son absence là-bas **refuse tout envoi vers un
tiers**, ce qui est un défaut de configuration et non une panne. Quand la
cible versionne `private/`, l'union y laisse une modification non commitée.

## Les sessions Claude Code de la machine

Une session ouverte ailleurs porte déjà le contexte d'un travail, et lui poser
une question sans le retaper vaut le détour. Elle vit sous « Assistant › IA »,
dans la section **Agents** et non parmi les serveurs : une session est un
processus adressé par identifiant, un serveur est un hôte adressé par port, et
les mettre dans une même section ferait partager les mêmes chiffres à deux
modèles mentaux.

Cet écran liste les harnais que ce dépôt connaît de nom, et il n'en cache
jamais un. Sous Agents viennent ceux qu'un adaptateur pilote, Claude Code,
Open Code et Aider : celui dont le binaire manque garde son numéro, grisé,
avec ce qui manque dit sur la même ligne. Les autres sont listés sous `Autres
harnais…` : un installé se lance tel quel, dans ce terminal à la racine du
dépôt, puisqu'aucun écran ne lit ses séances ; un absent propose sa pose.

Aider n'a pas de répertoire de séances : il écrit son historique dans le
dépôt où il tourne, que `.gitignore` tient hors de l'index. Son écran le
lance, lui pose une question en mode `ask`, qui ne modifie rien, et relit la
fin de cet historique. Il parle au serveur en usage dans `Serveurs LLM`, par
`--openai-api-base` et un modèle `openai/`, avec la clé de l'entrée du
coffre propre à ce serveur, passée par l'environnement, jamais par argv, et
posée de sorte qu'une clé de `~/.env` ne puisse la remplacer. Rien ne part
vers un serveur qui ne fait tourner aucun modèle, et un tiers se retape à
CHAQUE lancement : Aider envoie une carte des fichiers du dépôt, pas
seulement ce qu'on tape. Sans serveur choisi, il prend sa propre
configuration après un oui, puisqu'elle peut viser un fournisseur en nuage.
Tout lancement passe `--no-auto-commits`, les messages d'Aider ne suivant
pas la convention de ce dépôt, et `--git-commit-verify`, pour qu'un
`/commit` tapé dans Aider passe par les hooks du dépôt. Un premier Ctrl+C
n'atteint qu'Aider, qui arrête la réponse en cours.

`Installation › Installer un harnais…` les installe tous sauf Gemini CLI, dont
la seule pose est `npm -g` et dont le répertoire varie avec l'installation de
Node. Claude Code et opencode passent par les installateurs du déploiement de
VM ; les quatre autres par leurs installateurs officiels, lus dans leur
documentation et leur script d'installation mais pas encore lancés par ce
dépôt, ce que l'écran de pose dit avant d'afficher la commande et d'exiger un
oui.

Deux dangers ont dû être mesurés avant de le proposer. Un pid ne prouve pas
qu'une session vit — les pids se recyclent, donc la vivacité exige le pid ET
le moment de démarrage du processus. Et l'outil ne REFUSE pas de reprendre une
session qu'un terminal tient, son garde-fou écartant les détenteurs
interactifs ; deux écritures scindent alors la transcription et une branche est
orpheline. Une copie est branchée par défaut, et écrire dans une session tenue
exige de retaper le pid du détenteur.

La frontière de vie privée est celle que le système a déjà tracée. Le registre
est lisible par tous, donc pid, répertoire, nom et identifiant n'y sont pas des
secrets. Les transcriptions ne le sont pas : il n'en sort que deux champs de
STRUCTURE — le répertoire de travail et la branche git — jamais un titre, une
invite ou un message. Le répertoire y est LU plutôt que dérivé du nom du
répertoire qui la contient, parce que cette transformation change les
séparateurs, les points et les tirets bas en tirets et ne s'inverse donc pas.

## Ce qu'un agent coûte, et ce qu'il porte

Trois sources y répondent et elles ne se valent pas. L'écran dit de laquelle
vient chaque chiffre, parce qu'un tableau qui mélange une mesure et une
approximation fait accuser le mauvais composant.

**Le disque sait déjà presque tout.** Chaque transcription porte une ligne
`cost-state` — coût en dollars, durée d'horloge, durée d'API, durée d'outils,
lignes de code — et chaque message d'assistant porte son propre `usage` de
jetons. Rien à installer, rien à activer, aucune trace posée. Mais ces lignes
de coût ne sont PAS monotones : une compaction remet le compteur à zéro, et
une transcription porte plusieurs segments dont les champs ne se composent
pas. La dernière est retenue, et l'écran dit que c'en est une.

**Ce que le disque ne sait pas**, c'est QUEL outil, combien de fois et combien
de temps chacun. `totalToolDuration` est un agrégat : il annonce dix-neuf
minutes sans jamais dire que l'un d'eux en prend les trois quarts. Un jeu de
hooks le dit, une ligne par appel — et aucun événement de hook ne porte de
durée, donc deux sont écrits, avant et après, et leur identifiant d'appel les
recoud. Un appel dont l'après manque reste NON APPARIÉ plutôt que de se voir
attribuer une durée inventée.

**Un hook ne doit jamais faire échouer l'appel qu'il observe.** Un code non
nul sur `PreToolUse` BLOQUE l'appel d'outil, donc le script est enveloppé de
bout en bout et sort à zéro quoi qu'il arrive. Il n'importe rien du dépôt non
plus : il tourne des centaines de fois par session, dans un interpréteur neuf
chaque fois.

Ni la commande ni la réponse de l'outil ne sont écrites. Le journal compte des
appels, il ne garde pas ce qu'ils disent. Cela tient même là où la frontière
d'affichage a été levée : ce qui n'est pas écrit n'a pas à être protégé plus
tard.

## Ce qu'une session porte

Un delta n'est pas un état, et c'est le piège de tout ce domaine. Plusieurs
enregistrements sont réémis en cours de session et ne portent que ce qui a
changé : lire la dernière occurrence donne un fichier d'instructions là où
sept sont chargés, et une skill là où trente-neuf le sont. Chacun se corrige
selon sa forme — les instructions s'accumulent par chemin, une liste de skills
retient son entrée initiale — et celui dont la sémantique n'est pas
déterminable n'est jamais totalisé.

L'ancienne règle du paquet, « la structure oui, le contenu d'un message non »,
ne suffit plus : une transcription porte maintenant le texte intégral des
fichiers d'instructions, celui des skills, l'invite système et la sortie brute
d'un hook, dont aucun n'est un message. La forme opérante : **un chemin, un
nom, un compte, une taille ou une durée ; jamais un champ dont la valeur est
du texte libre de longueur non bornée.**

Un environnement se lit sans se recopier. Le noyau réserve déjà
`/proc/<pid>/environ` au propriétaire du processus, et un écran qui en imprime
une valeur en clair casse une frontière que personne n'a eu à écrire. Une
valeur ne s'affiche que si son nom est sur une liste fermée ET que sa valeur a
la forme attendue de ce nom ; le reste montre sa forme. Le caviardage par
motifs employé ailleurs dans le dépôt ne convient pas ici : il ne reconnaît
que `NOM=valeur` collé, et en deux colonnes alignées il laisse passer presque
tout.

## Un second harnais répond à une autre question

Open Code voisine avec Claude Code dans le menu, et les deux se ressemblent
assez pour tromper. Trois différences décident de la forme de son écran, et
chacune a été mesurée contre l'outil plutôt que supposée.

**Son listage est cadré sur le RÉPERTOIRE COURANT.** `claude agents` répond
« ce qui tourne sur cette machine » ; `opencode session list` répond « ce qui
s'est passé ICI », et aucun drapeau n'élargit la portée. L'écran dit donc sa
portée et imprime le répertoire avant de lister quoi que ce soit — sans quoi
il annoncerait « aucune séance » à qui en a vingt dans le dossier d'à côté.

**Le titre d'une séance est ENGENDRÉ par le modèle** à partir de la
conversation. Il a la forme d'un champ structurel et n'en est pas un, donc il
ne sort pas de l'adaptateur — la même règle qui garde hors de l'écran le titre
d'une session de Claude Code. Ce qui situe une séance sans la citer est son
identifiant et sa date ; la colonne du répertoire disparaît, puisqu'elle
répète celui que l'en-tête vient d'imprimer.

**Deux sources répondent, et elles ne pèsent pas pareil.** La base SQLite que
l'outil tient porte tout — coût, jetons, cache, lignes touchées, modèle,
agent, dates — en une lecture de moins d'une milliseconde, sur TOUTES les
séances. Les deux commandes du CLI demandent près de deux secondes pour moins,
et l'une des deux se tronque. La base est donc lue d'abord et le CLI sert de
repli, son schéma étant celui d'un tiers que personne ne promet stable.
L'écran nomme celle qui a répondu, car seule la base sait sortir du répertoire
courant.

**Ce même fichier porte des secrets, et c'est ce qui borne la lecture.** Il
tient les jetons d'accès et de rafraîchissement du compte, son adresse, et les
invites tapées par l'utilisateur. Une seule table est donc nommée, ses
colonnes énumérées une à une, l'ouverture en lecture seule, et un test refuse
toute autre table comme toute colonne d'authentification. `immutable=1` est
refusé aussi : il ignore le journal d'écriture anticipée, qui pèse ici
plusieurs mégaoctets, et rend ZÉRO ligne sur une base pleine — une réponse
fausse plutôt qu'une erreur, ce qui est pire.

**Seule la lecture est déclarée.** `opencode run` écrit dans l'arbre de
travail sans demander — une consigne de trois mots suffit à faire créer un
fichier — donc une entrée « question libre » y serait un piège. Elle reste au
CLI, où l'on va exprès, comme `delete`, `uninstall` et `upgrade`.

Deux formes de sortie piègent le décodage, et l'écran nomme le coupable au
lieu de s'accuser. Un listage VIDE n'est pas `[]`, donc le décoder lève ; et
`export` tronque sa propre sortie au-delà d'une soixantaine de kilooctets, en
sortant avant d'avoir vidé son tampon — trois exécutions du même export
rendent trois tailles, toutes coupées au milieu d'une chaîne. L'écran dit
qu'Open Code a coupé, ce qu'il faut savoir pour cesser de chercher un défaut
ici.

L'écran vivant de télémétrie montre les deux harnais dans un seul tableau,
chaque ligne marquée de l'icône du sien. Ce qu'Open Code ne mesure pas — les
tours, le contexte et sa pente, les durées d'API et d'outils — affiche un
TIRET et jamais un zéro : une colonne à zéro se lit « mesuré, et nul », ce qui
est faux et décourage de chercher ailleurs ce que l'autre harnais donne. La
ligne de résumé garde les deux séparés plutôt que de les fondre en un total,
le coût de Claude Code étant lu dans un `cost-state` qu'une compaction remet à
zéro là où celui d'Open Code est un champ de base stable.

**Le temps passé n'est pas le temps écoulé, et le tableau montre le premier.**
L'horloge d'une session compte tout ce qui s'est écoulé, y compris les heures
où personne ne regardait — elle annonce des centaines d'heures dès qu'une
session reste ouverte plusieurs jours. La colonne d'attention somme plutôt les
écarts entre événements de hook, chaque écart borné par un seuil d'inactivité
que ce paquet choisit et nomme. Rien n'est collecté pour elle : le journal des
hooks porte déjà l'instant de chaque événement. Sans hooks posés, la colonne
affiche un tiret et jamais un zéro, un zéro disant « cette session n'a pas
travaillé » là où la vérité est « rien n'est mesuré ».

**La série temporelle était sur le disque depuis le début.** Chaque message
d'assistant porte son instant et son modèle — présents sur les dix mille
échantillonnés. Les jetons par jour et par modèle viennent donc d'une somme de
messages et non de la lecture d'un `cost-state` : aucune compaction ne les
remet à zéro, aucun segment ne s'y perd, et ils s'additionnent d'une session à
l'autre sans la réserve qui pèse sur le coût. Le jour se lit en UTC comme la
transcription l'écrit ; le convertir en heure locale déplacerait des messages
d'un jour à l'autre selon qui regarde.

**Un appel d'outil finit de quatre façons, et l'écran les distingue.** Il est
fini, il a échoué, il a été interrompu, ou rien ne l'a jamais clos. Un seul
compte pour les quatre donnait un chiffre auquel aucun geste ne répond : un
échec se corrige, une interruption se relance, et un appel sans clôture ne dit
rien du tout. L'événement `PostToolUseFailure` porte la différence dans son
`is_interrupt`.

**La durée est celle que l'outil a mesurée, et non l'écart entre deux
instants.** Cet écart INCLUT le temps passé devant une demande d'autorisation,
donc un appel approuvé au bout de quatre minutes se lisait comme un appel de
quatre minutes et majorait la médiane par outil. L'événement de clôture porte
`duration_ms` ; l'écart ne reste qu'en repli, pour un binaire qui ne la porte
pas. Les deux champs sont numériques, et un filtre à chaînes les écartait en
silence — le défaut que le module voisin avait déjà payé sur le code de sortie
d'un hook.

**Le panneau du bas PERMUTE au lieu de s'empiler.** Un terminal n'a pas la
hauteur pour trois tableaux, et les empiler les réduirait à quatre lignes
chacun. La touche `v` fait le tour : par outil, qui répond à « lequel est
lent », et le flux des derniers appels, qui répond à « pourquoi ça bloque
depuis deux minutes ». Ni l'un ni l'autre ne montre de contenu — un nom
d'outil, une durée, une fin. La colonne de fin reste vide pour un appel
réussi, cas ordinaire qui n'a rien à signaler, et les trois mauvaises fins se
nomment au singulier : une ligne décrit un appel, là où le tableau par outil
en compte plusieurs.

**L'écran agit, et dit ce qu'il ne peut pas faire.** Un troisième panneau
liste les agents détachés qui tournent — vivants ET détachés, car la flotte
réunit deux sources : le registre annonce ce qui TOURNE, un balayage des
transcriptions annonce ce qui se REPREND, et une session dormante en sort sans
genre ni processus. L'offrir proposerait `stop` sur un fichier, et l'outil
répond « No job matching » avec un code de sortie NUL — rien ne paraîtrait
avoir échoué.

`n` lance un agent, son invite lue sur l'entrée standard et jamais dans l'argv,
où `/proc/<pid>/cmdline` l'expose à tout compte. `s` arrête celui qui est
surligné — sa conversation est gardée, donc rien à confirmer. `a` attache et
FERME donc l'écran : `claude attach` prend le terminal et ne peut pas le
partager. Une touche pressée dans un autre panneau ne fait rien, plutôt que
d'agir sur une ligne surlignée que personne ne voit.

**Le flux montre la commande, et rien n'a été collecté pour ça.** « Bash ·
1,2 s · échec » dit qu'une chose a raté sans dire laquelle. Le journal des
hooks garde `tool_use_id` et rien d'autre de l'appel — ni la commande, ni la
réponse — parce qu'y écrire `tool_input` mettrait chaque commande shell sur le
disque pour quatorze jours, ce qui est garder et non montrer. La commande est
relue dans la TRANSCRIPTION, où Claude Code l'avait déjà mise, au moment où
quelqu'un la demande. Trois centièmes de seconde par recherche dans trente
mégaoctets : le pré-filtre par sous-chaîne fait tout le travail.

Un piège s'ajoute, et il cache un appel sur trois : un outil lancé par un
SOUS-AGENT s'écrit dans le fichier de celui-ci, sous le répertoire de la
session, alors que le hook l'annonce sous l'identifiant de la session PARENTE.
Les deux endroits sont donc balayés, la transcription principale d'abord.

Un volet de détail s'ouvre sur l'appel surligné et montre la commande avec sa
sortie. C'est le seul volet du paquet qui affiche du contenu, alors il le dit,
en première ligne plutôt qu'en dernière — une longue sortie pousserait
l'avertissement hors de l'écran.

**Les tableaux tiennent dans le terminal, parce qu'ils y ont été mesurés.**
Les colonnes s'étaient accumulées une par fonctionnalité sans que personne
regarde la largeur : douze en réclamaient cent vingt-quatre, et le flux
quatre-vingt-quinze dont cinquante-cinq pour la seule commande. Un terminal de
quatre-vingts colonnes — le défaut le plus répandu — n'en montrait ni l'un ni
l'autre. Rien n'était cassé, Textual fait défiler ; mais un tableau de bord
qu'il faut faire défiler ne se lit plus d'un coup.

Deux correctifs, mesurés tous les deux. La colonne de commande prend CE QUI
RESTE plutôt qu'un soixante fixe, donc elle ne déborde plus d'un terminal
étroit et ne gaspille plus celui d'un large. Et le tableau des sessions ne
montre que les colonnes qui tiennent, par ordre d'importance — quelle session,
quel projet, combien ça coûte, où en est son contexte —, refaites seulement
quand leur nombre change, les recréer à chaque tour remettant le curseur en
haut sous les doigts de qui lit. Un nom de projet se coupe par la GAUCHE : une
famille de dépôts partage son préfixe et se distingue par ce qui suit.

**Deux gestes coûtent quelque chose, et l'écart entre leurs gardes est tout le
propos.** `l` relance l'agent surligné sur le binaire courant — le travail en
cours est coupé, donc un oui est demandé, mais la conversation survit et c'est
ce qui le distingue du suivant. `x` supprime la séance ET son arbre de travail,
et rien ne la récupère : l'identifiant se retape en entier, le long et non
celui de huit caractères. Une frappe sur « o » se donne par réflexe ; recopier
trente-six caractères oblige à regarder ce qu'on détruit. Les deux agissent
avec l'identifiant COURT, le seul que les sous-commandes acceptent — la retape
est une garde, pas un argument.

**La sortie brute d'un agent va au terminal, parce qu'elle n'est pas du
texte.** `claude logs` imprime un ÉCRAN et non un journal : des centaines de
séquences d'échappement, des retours chariot, aucun saut de ligne, et des
positions de curseur absolues. Dépouiller les codes rend une seule ligne
illisible, donc aucun panneau de tableau n'y peut rien. `j` suspend
l'application le temps que l'outil peigne, puis une ligne demande Entrée pour
revenir. Ce qui paraît là est du contenu — la conversation, les commandes, ce
qui a été lu — et cette même ligne le dit. Rien n'en est gardé : la sortie
n'est jamais capturée, donc il n'existe même pas de copie à écrire.

**Un pied de page ment par omission, donc une touche mène à toutes les
autres.** Il tient sur une ligne et se coupe à droite : sur un terminal de
quatre-vingts colonnes — la largeur d'une fenêtre qu'on n'a pas élargie —
quatre touches sur onze tombaient hors champ, dont les deux qui détruisent.
Rien à l'écran ne disait qu'elles existaient. `h` ouvre la liste entière en
phrases, et un chiffre y agit sur la ligne surlignée pour qui ne veut pas
les apprendre. Le pied de page, le panneau et les numéros lisent la MÊME
table, puisque c'est la recopie qui avait laissé quatre touches sans mention
nulle part ; un test garde `h` dans les quatre-vingts colonnes quoi qu'on
ajoute ensuite.

Le panneau est MODAL, pour la raison même qui le fait exister. Empilé sous les
tableaux, il réclamait six lignes de plus qu'un terminal de vingt-quatre n'en
offre, donc ses trois dernières entrées — dont les deux qui détruisent —
passaient sous le pli sans que rien ne le signale. Ce qu'il masque est déduit
de ce qui est à l'écran plutôt qu'énuméré, et un test garde ses seize lignes
dans quatre-vingts colonnes sur vingt-quatre.

**L'écran lit sur un fil, et le chiffre qui l'a décidé est une queue.** Un tour
replie dix-neuf transcriptions, le journal des hooks, la base d'Open Code et la
flotte : 230 ms en médiane, 408 au pire, un cinquième du pas de deux secondes
pendant lequel aucune touche n'était vue. Ce n'est pas la moyenne qui a
tranché — le listage des agents est un sous-processus dont le délai est de
quinze secondes, et un outil muet figeait l'écran d'autant, « q » compris. Le
relevé traverse le fil comme une valeur qui ne partage rien ; seule la boucle
d'événements touche un widget. Une génération fait jeter le relevé d'un fil qui
travaille encore sur le monde d'avant « r », et un tour qui tombe pendant une
lecture est SAUTÉ plutôt que mis en file — une file, sur une machine lente,
grandit sans qu'aucun tour ne montre jamais l'état du moment. Mesuré après :
1,4 ms au pire sur la boucle.

**La colonne du flux montre ce qui situe, jamais ce qui a été dit.** Un appel
porte une commande shell, un chemin, une URL — ou du texte libre : l'invite
donnée à un sous-agent, un motif de recherche. Les trois premiers tiennent
dans une ligne de tableau sans rien révéler de la conversation ; le dernier
non, et un appel `Task`, qui n'a pas de commande, y étalait son invite
entière dans une colonne qui déclare ne montrer aucun contenu. Elle dit
désormais « contenu », et c'est le volet de détail — qui prévient — qui le
montre. Une URL y perd ce qui l'authentifie, comme dans le module MCP : la
frontière qu'on a levée porte sur le CONTENU, jamais sur les secrets.

**Tout ce qui vient d'un `cost-state` se tait quand il n'y en a aucun.** Neuf
des dix-huit transcriptions d'une machine ordinaire n'en portent pas — session
interrompue, version antérieure, session neuve. Le coût le disait déjà par un
tiret ; les durées et les lignes touchées, qui viennent du même
enregistrement, affichaient « 0 ms » et « +0/−0 », ce qui se lit « mesuré, et
nul ».

## Les modules

| Fichier | Ce qu'il porte |
|---------|----------------|
| `__init__.py` | les deux règles qui gouvernent tout ce qui suit |
| `fingerprint.py` | qui répond sur un port : l'échelle, et son transport |
| `capabilities.py` | ce qu'un serveur annonce savoir faire, en trois paliers d'honnêteté, et l'appariement d'une exigence |
| `servers.py` | les serveurs retenus : poignées opaques, lecture et écriture |
| `backends.py` | parler à une destination : un serveur HTTP, ou le CLI `claude` |
| `chat.py` | les tours d'une conversation, et les commandes qui la pilotent |
| `discover.py` | quels couples (hôte, port) méritent une reconnaissance, et la frappe |
| `mesure.py` | ce qu'un tour a coûté, et la ligne qu'il écrit sous `private/` |
| `perf_tui.py` | l'écran vivant : le tableau des tours, le flux, la saisie |
| `sessions.py` | les conversations gardées sous `~/.erplibre`, et reprises |
| `panorama.py` | le relevé des modèles ouverts et des moteurs, et l'âge de ce relevé |
| `apertus.py` | installer Apertus : quelles étapes, dans quel ordre, sur quelle machine |
| `apertus_state.py` | où en est l'installation d'Apertus de chaque machine, gardé sous `~/.erplibre` |
| `agents/specialistes.py` | les agents spécialisés déclarés ici, et ce qu'on confie à chacun |
| `agents/fond.py` | les agents détachés : ce qui tourne, ce qui revient, ce qui est perdu |
| `gpt.py` | le catalogue : charger, refuser, et ne jamais casser le menu |
| `context.py` | ce qu'un contexte déclaré peut lire, et ce que la porte autorise |
| `claude_sessions.py` | les sessions Claude Code de la machine : lesquelles vivent |
| `models.py` | poser et retirer un modèle : la seule écriture vers un serveur de modèles |
| `transfert.py` | ce que la configuration IA d'ici devient chez une autre installation : la charge et les blocs qui l'écrivent |
| `harness/registre.py` | quels harnais d'agent cette machine porte, et ce qui manque aux autres |
| `harness/claude.py` | l'argv des cinq sous-commandes d'un agent détaché, et ce que chacune coûte |
| `harness/opencode.py` | les séances d'Open Code et leur coût, en lecture seule, et les trois formes que prend sa sortie |
| `harness/aider.py` | les lignes de commande d'Aider, son fichier de question, et son historique |
| `agents/detail.py` | la commande et la réponse d'un appel, relues dans la transcription et jamais collectées |
| `agents/statistiques.py` | ce qu'une transcription dit d'une session : jetons, coût, durées, contexte |
| `agents/tui.py` | l'écran vivant, rafraîchi sans relire ce qu'il a déjà replié |
| `agents/journal.py` | le journal des appels d'outils : une ligne par événement, et leur appariement |
| `agents/hooks/evenement.py` | le hook qui écrit un événement, et ne doit jamais faire échouer l'appel |
| `agents/pose.py` | poser et retirer les hooks, à l'un ou l'autre des deux endroits |
| `agents/disque.py` | ce que Claude Code occupe, par répertoire et par session |
| `agents/mcp.py` | les serveurs MCP : ce qui est déclaré ici, et ce qu'il faut demander |
| `agents/contexte.py` | ce qu'une session a chargé : modèle, machine, instructions, skills |
| `agents/environnement.py` | l'environnement d'un processus, lu sans le recopier |
| `../assistant_menu.py` | le mixin : demander et afficher, hors du paquet |

Aucun de ces modules n'importe `todo.py`, qui coûte près d'une seconde et
imprime en arrivant. C'est le mixin du menu qui les branche sur le CLI, et un
test par sous-processus dans `test_assistant_menu.py` tombe en rouge le jour
où l'un d'eux y touche.

<!-- [en] -->
## Tests

<!-- [fr] -->
## Tests

<!-- [common] -->
```bash
make test_unit_file F=test/test_assistant_fingerprint.py
PYTHONPATH=. ./.venv.erplibre/bin/python test/test_assistant_servers.py
for f in test/test_assistant_*.py; do
  PYTHONPATH=. ./.venv.erplibre/bin/python "$f"
done
```
