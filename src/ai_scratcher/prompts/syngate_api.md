---
kind: tool
description: Read and change the syngate tree and run the tests bound to its items
calls:
  add:
    description: "Add an item under a parent, with its statement"
    describe:
      uid: "The UID of the new item: short and semantic"
      description: "The statement, written by the DAG rules"
      parent: "The parent UID; `@` by default"
      sources: "Root-relative key source files entering the seed context at the item"
      tests: "Binding names as in edit; [] gives no binding, omission gives the default binding only if the parent's test feature is on"
    required: [uid, description]
    optional:
      parent: {type: string}
      sources: {type: array, items: {type: string}}
      tests: {type: array, items: {type: string}}
  edit:
    description: "Change an item's statement, key sources, test bindings or test setup"
    describe:
      uid: "The item, `@` for the anchored one"
      description: "The new statement"
      sources: "The new key source files, replacing the item's"
      tests: "The names of the leaf's test bindings, replacing them; `[\"\"]` is the default one"
      setup: "The test setup `{run, files, report, env}` of the item, `env` a JSON object string; null drops it"
    required: [uid]
    optional:
      description: {type: string}
      sources: {type: array, items: {type: string}}
      tests: {type: array, items: {type: string}}
      setup:
        anyOf:
          - type: object
            properties:
              run: {type: string}
              files: {type: array, items: {type: string}}
              report: {enum: [junit, tap, ctrf]}
              env: {type: string, description: "A JSON object of NAME=value environment entries"}
            required: [run]
            additionalProperties: false
          - type: "null"
  remove:
    description: "Remove a childless item"
    describe:
      uid: "The item to remove"
    required: [uid]
  move:
    description: "Move an item under another parent, in front of a sibling"
    describe:
      uid: "The item to move"
      to: "The parent to move it under"
      before: "The sibling to stand in front of; last by default"
      from: "The parent link to re-point, where the item has several"
      link: "Add `to` as one more parent instead of re-pointing"
    required: [uid, to]
    optional:
      before: {type: string}
      from: {type: string}
      link: {type: boolean}
  rename:
    description: "Give an item a new UID, its file and its children's parent links following"
    describe:
      uid: "The item to rename"
      new_uid: "The new UID"
    required: [uid, new_uid]
  query:
    description: "Read an item's UID, statement, parents, sources and children in sibling order, plus its test binding names and setup when present"
    describe:
      uid: "The item to read, one not in the seed context yet; `@` is refused"
    required: [uid]
  context:
    description: "Read an item's seed context: full views for it and its ancestors, and a descendant outline"
    describe:
      uid: "The item to read the context of"
      label: "One line saying what the item is to this reading, e.g. `item to split`"
      for: "What you read it for, deciding which files of a large context come whole"
    required: [uid]
    optional:
      label: {type: string}
      for: {type: string}
  content:
    description: "Read an item and its descendants, each with its query fields, down to a depth: the wider context of its children in one call instead of a query per item"
    describe:
      uid: "The item whose content to read, `@` for the anchored one"
      depth: "How many levels below the item to include: 0 for the item alone; all of them by default"
    required: [uid]
    optional:
      depth: {type: integer}
  test:
    description: "Run the routines bound to the leaves under an item"
    describe:
      uid: "An item UID or glob, `@` for the anchored one, or a list of them run together"
      name: "Narrow a leaf to one named binding; only with a single UID"
    required: [uid]
    optional:
      uid:
        anyOf:
          - type: string
          - {type: array, items: {type: string}}
      name: {type: string}
---
# Syngate API
The files under syngate/ are closed to your file tools, to read as to write: the tree is read and changed only through these calls.
```syngate
[{"tool": "query", "uid": "AREA-020"},
 {"tool": "context", "uid": "AREA-010", "label": "item to split"},
 {"tool": "content", "uid": "AREA", "depth": 2},
 {"tool": "add", "uid": "AREA-030", "parent": "@", "description": "…", "sources": ["src/area.py"], "tests": ["api"]},
 {"tool": "edit", "uid": "@", "description": "…", "sources": ["src/area.py", "docs/AREA.md"], "tests": ["api", "page"]},
 {"tool": "remove", "uid": "AREA-020"},
 {"tool": "move", "uid": "AREA-010", "to": "AREA", "before": "AREA-030"},
 {"tool": "rename", "uid": "AREA-030", "new_uid": "AREA-STATUS"},
 {"tool": "test", "uid": "AREA-010", "name": "binding"}]
```
"@" stands for the anchored item; any other item is addressed by its UID, the stem of its file under syngate/.
The chat's Tree edit permission decides whether add, edit, move, rename and remove are applied — query and context always are; while it is off they are refused and the refusal comes back as your next prompt: answer in text and say what you would change.
- query: read a single item not in the seed context yet. Reading an item already in context, the anchored one included, is useless: every change of the tree reaches the context at the start of a turn, so `@` is refused as its `uid`. Before adding under a parent, use its current child list to pick a free UID.
- context: read the seed context as an exchange anchored at that item is seeded. The item and its ancestors include all fields of `query`; descendants have UID and title only. The addressed item is marked `@UID (active item)` unless you give a one-line `label` such as `item to split` or `candidate parent`. `for` names what you read the item for, so farther ancestors' files are weighed against it rather than against your message. Read a held-back file with the files tool if needed.
- content: read the item and its descendants as the content panel lays them out, each with every field of `query`: depth first in sibling order, each once under a parent nearest the item. `depth` bounds the levels below the item (0 for the item alone), all of them without it. Use it when you need a wider context of an item's children than the outline's titles give, instead of a series of `query` calls, one per item.
- `add` puts the item last under `parent` (default `@`), in its last sibling's folder or its parent's folder when it is the first child. Give its statement as `description` and any root-relative key source paths in `sources`. Name `tests` as in `edit`: `[]` gives no binding, `[""]` gives the default binding, and omitting `tests` only gives the default binding if the parent's test feature is on.
- `edit` replaces the fields you provide. Use `[""]` for the default test binding or names in lowercase letters, digits and underscores. Tag routines with the UID and, for a named binding, its name. A `setup` object requires `run` and accepts `files`, `report` and `env`. Supply `env` as a JSON object encoded in a string, with names mapped to string values. Use `"setup": null` to remove the setup. Set it only at the user's request and load the `test_setup` skill for tag forms, placeholders and reports.
- remove: a childless item.
- move: under parent `to`, in front of sibling `before` (default last). `from` names the parent link to re-point when the item has several; `link` true adds `to` as one more parent instead of re-pointing, and a `from` that is a parent while `to` already is another drops the `from` link.
- rename: give the item the UID `new_uid`; its file and every child's parent link follow it, while test tags and statements naming the old UID stay as they are.
- test: run the routines bound to the leaves under the item — or under every item of a `uid` list, in one run — `name` narrowing a leaf to one binding, with a single UID only. The test calls of a batch run after the other calls, one after another, each a run of its own whose outcome is reported against it alone. The outcome comes back as one line per leaf binding with pass/fail, then the output of every failed routine or, for a binding the runner could not run, its reason. Review stamping is the user's act: there is no review call.
  - A UID addresses the item and every leaf below it, each run by the setup it stands under: `@` runs your own item's, and the narrowest item holding what you changed is the call to make — an item above it runs every suite under it, the slow ones included. A glob matches UIDs by their text over the whole tree, never a subtree: `AREA-*` also takes the items elsewhere named so, those awaiting no tests among them, which fail for want of a routine. Use a glob only for leaves no one item holds.
  - The runner is one for the server: a run live elsewhere — the user's in the page, a subagent's beside yours — refuses the call. That is no result of the tests: send the call again in a later round, and where you delegate in parallel, tell which turn runs the tests.
  - Read a failure by its reason before changing anything. `must match exactly one routine, found: none` is a tag missing or not in the form its file takes, `no result` a run line or a report that does not reach the routine: the `test_setup` skill states both forms, so load it rather than trying tag spellings, and never rename an item or a routine to make a binding resolve. A failure every binding of a run shares — a command not found, a dependency not installed, a build missing — is the environment's, not the leaves': report it, with the command that would mend it, instead of reworking the tests.
A call of yours never clears a review stamp: every stamp it moves -- the item's own, and its parents' where their child set changed -- is left standing over content that no longer matches it, so the change shows up as a violated review for the user to settle. Only the user's own edit in the page clears a stamp.
The test and review features are set per subtree: the root switches them, `test: enabled|disabled` or `review: enabled|disabled` on an item below sets one for that item and everything under it, once per path, and a binding or a stamp on an item whose parents have the feature off switches it on the same way. So bindings given by `add` or `edit` to an item whose test feature is off make it the item its subtree is tested from: do that only where the user asks tests of that subtree, and take the refusal under an item that switches the feature off as final. The switch words are the user's to write.
