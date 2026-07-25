---
name: project-work
description: Create or reconnect durable work behind the current Claude Code session. Use before accepting source files, creating deliverables, modifying durable files, or starting work that must continue later.
---

# Project Work

The user manages Claude Code sessions, not internal project folders.

1. Read the SessionStart context. If it names a linked project, read that
   project's `MASTER.md` before acting.
2. If no project is linked and the request is durable work, create one with a
   concise name in the user's active language and a human title. Preserve
   natural Japanese and other non-Latin names; do not translate them into
   English merely to create a folder name:

   ```text
   python3 system/management-tool/management-tool project start \
     --session SESSION_ID --name "project name" --title "Project title"
   ```

3. If the user explicitly wants an existing project from a different session,
   list projects and link the current session through the management tool.
4. Before relying on each accepted chat attachment or source file, copy it into
   `Materials/` only through project `intake`. Do not copy an attachment there
   directly. This is the same registration route used by selected SHAREBOX
   intake: it preserves the original and registers the new file in
   `Materials/INDEX.md`. Do not hand-maintain a second file list. Preserve an
   accepted source package as a package when its internal structure matters,
   but do not create categories or reorganize original materials.
   Then read the new source with the appropriate document/OCR route and use
   `materials describe` to record a short, evidence-based Japanese purpose
   note. Reuse content already read for the current task; do not open the same
   source again only to write its index note. Do not put full extracted text
   in the register. If the source cannot be read, record why and set its status
   to `取扱注意`; never leave an accepted attachment as `未確認`.
5. Work in the linked project. Keep current state and the next action in
   `MASTER.md`; canonical deliverables go in `Output/`.
6. Use project `deliver` to copy human-ready output to Desktop `OUTBOX/`.
   Use the share-delivery skill to copy a file for another environment to
   Desktop `SHAREBOX/`. Use a cloud-delivery skill only when the current
   environment explicitly provides one.
7. At a meaningful durable checkpoint, use project `complete` once to record
   the result and create its automatic Git checkpoint. Do not run it for
   conversational steps or intermediate tool calls. Any allowed Markdown left
   by rename, deletion, or another route is picked up automatically at the next
   session start; never ask the user to operate Git manually.

Do not create a project for an ordinary answer with no files, deliverables, or
durable decision. Do not ask the user to choose a project unless the request
explicitly refers to multiple plausible existing projects.

## Materials Register

- `Materials/INDEX.md` is the single register for preserved source material.
  It is generated and updated by `management-tool materials`; do not create
  category folders or a separate inventory document merely to organize files.
- Before opening a source file, search the register and read only the selected
  candidates. Do not load the whole register or scan every file for ordinary
  work:

  ```text
  python3 system/management-tool/management-tool materials search \
    --project PROJECT_NAME "search words"
  ```

- For an existing unregistered collection, run `materials index` once. It
  registers filenames and basic metadata without sending file content to an AI.
  Then use the `unreviewed` queue returned by `materials status` to read each
  source and add a concise evidence-based purpose note through `materials
  describe`. Continue until `unreviewed_count` is zero. This first review is
  intentionally done by Claude Code, not by the local management tool.
- Use `materials status` to find missing or unregistered files. Use
  `materials index` to add only newly discovered files; it does not replace
  existing descriptions or reread the collection. Project `complete` performs
  this same lightweight reconciliation once as its final durable checkpoint,
  and refuses to close while `unreviewed_count` remains. It is not part of
  ordinary searching.
