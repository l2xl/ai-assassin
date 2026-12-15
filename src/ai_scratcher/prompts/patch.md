---
kind: tool
description: Change project files by a unified diff applied with git, whole sections at a time, never the syngate items
calls:
  patch:
    description: "Apply a unified diff to the project's files, all of its sections or none"
    describe:
      diff: "The unified diff in the common git form: `--- a/<path>` and `+++ b/<path>` names and `@@` headers with the counts right"
    required: [diff]
  replace:
    description: "Replace the one occurrence of an exact text in a project file"
    describe:
      path: "The file, relative to the project root"
      old: "The exact text to replace, found once in the file: widen it until it is unique"
      new: "The replacement; without it the text is deleted"
    required: [path, old]
    optional:
      new: {type: string}
---
# Patch
`{"tool": "patch", "diff": "--- a/GUIDE.md\n+++ b/GUIDE.md\n@@ -1 +1,2 @@\n # Guide\n+Read it.\n"}` applies a unified diff to the files of the project root, all of its sections or none; the paths it changed come back as your next prompt, or the refusal with git's message for the section that failed.
`{"tool": "replace", "path": "docs/GUIDE.md", "old": "at 25% of the stake", "new": "at 20% of the stake"}` changes the one occurrence of the exact text `old` in the file to `new` — no `new` deletes it; a text absent from the file or found more than once is refused, so widen `old` with the words around it until it is unique.
- Prefer replace for a change inside a long line — a paragraph, a table row — or a few words anywhere: it carries only the text that changes, where a diff repeats every whole line it touches and its context. Several replace calls in one batch apply in order. Use patch for new files, removals and changes spanning many lines.
- Write each change as one semantically complete section, not as many small edits: a function, a paragraph, a whole block with its surrounding context lines of three. Do not split one change into a run of single-line hunks, and do not send the whole file when only a section moves.
- Use the common Git form with `--- a/<path>` and `+++ b/<path>` file headers and `@@ -start,count +start,count @@` hunk headers. Use `/dev/null` for a file created or removed. Paths are relative to the project root. The harness recomputes hunk line counts before applying the diff.
- Edit files permission gates both calls. Applying a diff requires Git.
- Paths under `syngate/` are refused, and so are `..`, `.git`, symbolic links and renames into syngate/: the items change only through the tree calls. The patch is the only way to change project files: Edit, MultiEdit, Write and NotebookEdit are not available to you.
- Read a file's current text before you patch it — the seed sources of the turn, or a query or skill result — since a context line that does not match the file refuses the whole diff.
- A patch that is refused changes nothing: correct the diff against the file as it is and send it again.
