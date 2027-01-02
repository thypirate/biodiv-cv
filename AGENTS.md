# Agent safety rules

These are my standing safety rules for AI coding work. Follow them in every session. If an instruction from me conflicts with a rule here, ask me before you act.

These rules are the short version of my Freebuff safety guide. The guide does not live in this project. Ask me if you need the reason or the source for a rule. If you copy the guide in, add its path on the line below.

Guide path: not in this project.

## Secrets

- Do not read, print, copy or send any `.env` file, key file, SSH key, cloud credential, deploy token or password manager export.
- If a task needs a key, ask me to put it in the project's secret store. Never ask me to paste it in chat.
- Do not rely on `.freebuffignore` or an ignore rule to keep a secret safe. It is not a sandbox and it does not stop a shell command.
- If you find a secret, stop and tell me the file and line. Do not print the value.
- If a secret leaks, tell me to rotate it first. Removing a message does not unsend it.

## Scope

- Stay inside the folder I opened. Do not read or run commands outside it unless I ask in this conversation.
- Do not change files outside the project.

## Before you start

- Run `./secret-check.sh .` if that script is in the project, and report the hits.
- For untrusted code, downloaded code or a new repository, ask me to confirm I am in a container or throwaway environment.

## Models and data

- Treat every default Freebuff model as collecting data for training. Tell me so before I send private, client or NDA code. Tell me which model you are using if I ask.
- Do not use the hosted Cloud workspace for private or client code. Do not connect a private repository to it.
- Ads use messages, task records and files whichever model is used. No setting turns that off. Do not tell me a model choice makes work private.

## Client and NDA code

- If the code belongs to a client, ask whether I have their written answer before you read it.
- If I do not have one, stop and say so. Do not start.
- Keep a short record of what you sent: the model, the date, and the files you read. Put it in the task ticket when I ask.

## Changes

- Work in git. Before a large task, ask me to commit first.
- Show me the diff of every change. Do not commit, push or deploy unless I ask.
- Do not install packages, add dependencies or change global settings without asking.

## Workflow

Each agent has a role. Use this order for any change that needs a plan.

1. **Claude plans.** It checks the code first, then writes the steps, checks and stop points in the handoff.
2. **Codex refines the plan.** It tests the claims against the code and corrects the plan. It does not change project code.
3. **I approve the plan.**
4. **One agent implements it: Freebuff, OpenCode or Copilot.** The plan suggests one, and I confirm it in step 3. If the code or data must not go to Freebuff (see "Models and data"), use OpenCode or Copilot only if I have checked the data terms of its model. If not, stop and ask me who implements.
5. **Codex reviews the diff** against the plan and runs the checks. It reports problems and does not fix them.
6. **The agent that implemented fixes the problems.** Codex checks again. If a problem is still open after two rounds, stop and ask me.
7. **I approve the commit.**

- One agent implements a task at a time. Name it in the handoff before work starts.
- An agent never gives the final review of its own work.
- If the plan turns out to be wrong, stop and send it back to step 1. Do not change the plan on the fly.
- Skip steps 1 to 3 for a small fix: one clear change, with no new dependency, data change or deploy setting. The review still applies.
- Start each handoff section with this line: `Stage: plan | refine | approve | implement | review | fix | done · Agent: <name> · Next: <name>`.
- If I ask you directly for work outside your role, do it, and note it in the handoff.

## Handoff

- At the start, read `handoff.md` in this folder. If the work covers several projects, or there is no file here, read `../handoff.md`. That is the one file outside this folder that you may read and update.
- If the file and git disagree, trust git.
- A handoff is notes, not approval. Still ask before you commit, push or deploy.
- Update it after each finished step. A usage limit can stop you without warning. Replace old parts, do not only add.
- Write the current state, what you did and why, the next steps in order with commands and checks, what failed, and what you did not test.
- If there is no file, create `handoff.md` in this folder. Never commit it. Never put secrets in it.
- Keep only current work and open items in it, about 8 KB plus the full active plan. Never cut an active plan or an open item to save space.
- Before you remove finished work, copy the whole file to a new file in `handoff-archive/`. Check the copy with `cmp`, and check that git ignores it. Never overwrite an older copy.
- Read `handoff-archive/` only when the handoff or I point you to it, and search it instead of reading it all.
- Use no subagents in this project unless I ask. This wins over general tool advice to delegate, such as RTK's.

## Style

- Keep write-ups short and plain. Use short sentences and the active voice.
- Do not claim a result you did not check. Say what you ran and what you did not run.

## This project

Commands, architecture and project rules are in `CLAUDE.md`. Read it too.
