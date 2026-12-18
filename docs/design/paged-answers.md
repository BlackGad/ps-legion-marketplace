# Paged answers

**Status: not built.** All read tools use the same paging rule for text
or lists that can grow.

## Why pages

An agent reads a tool answer into its context, and agent clients cut or
refuse answers above their own output limits. Those limits differ by
client and change between versions. If Legion keeps every answer below one
budget it controls, a reader gets the whole answer in every client and
Legion need not check each client's limit.

A long answer split into pages also needs a way to tell whether the source
changed between two pages. Legion stamps every change of its
state with a [tag](coordination.md#tags), so the pages reuse it.

## The budget

Legion measures a page in characters and counts two characters for each
token.

- An MCP call defaults to 20,000 tokens, which is 40,000 characters,
  because a model's context is limited.
- The shell bridge `legion mcp` defaults to the whole answer, because
  scripts and integrations read JSON and have no context limit.
- A caller may set `max_tokens` to any value, larger or smaller than the
  default, and both defaults honour it. Legion holds a small value at a
  fixed minimum.
- `max_tokens: 0` returns the whole answer as one page, with `page` 1 and
  `pages` 1 and the same fields as any other page.
- Text splits only between lines, and a list splits only between items.
  A page never ends in the middle of a line or an item.
- A single line or item longer than the budget gets a page of its own.

## The answer

A paged read uses the usual [answer](commands.md#the-answer). `data`
holds the tool's own result for this page and four more fields.

| Field | Holds |
| --- | --- |
| `page` | This page's number, starting at 1 |
| `pages` | The number of pages in this version of the answer |
| `tag` | The version of the source the page was cut from |
| `next` | A plain instruction for reading the next page, naming the tool, `page` and `tag`; empty on the last page |

The tag and the content come from the same snapshot, as with the per-file
`tags` that strategy reads return. Each change to Legion's state
gets a new tag that is larger than every earlier one, so the newest tag
among the files a read covers changes whenever any of them changes. That
newest tag is the page tag.

## Reading every page

```mermaid
sequenceDiagram
    participant Reader
    participant Tool as Read tool
    Reader->>Tool: page 1
    Tool-->>Reader: page 1 of 2, tag A, next
    Note over Tool: the source changes, new tag B
    Reader->>Tool: page 2, tag A
    Tool-->>Reader: changed, read again from page 1
    Reader->>Tool: page 1
    Tool-->>Reader: page 1 of 2, tag B, next
    Reader->>Tool: page 2, tag B
    Tool-->>Reader: page 2 of 2, tag B, next empty
    Note over Reader,Tool: complete under one tag
```

- Page 1 needs no tag; leaving `page` out means page 1.
- Every later page is asked for with the tag of the page before it, and
  `next` says how until the last page, where it is empty.
- When the source has changed since that tag, Legion answers that it
  changed and the reader starts again from page 1. A reader never gets
  pages from two versions.

A read counts only when the reader reaches the last page under one tag.
Anything Legion records about a read, such as the context tool's last
complete read, is recorded only then.

## Where it applies

The [tools](commands.md#tools-by-noun) that page their answers are
`context` with `view`, `goals`, `backlog`, `activity` and `status`.

The takeover brief returns up to 50 items per list with `partial` and
`full_read` and previews each file up to 16 KiB. `progress` returns the
last 64 KiB of member output.

## Adding a paged tool

Any read tool whose text or list can grow pages its answer, so these
guarantees hold for it as for the others:

- it accepts the optional `page`, `tag` and `max_tokens` inputs;
- its answer and tag come from one snapshot of its source;
- its pages follow this budget and carry `page`, `pages`, `tag` and
  `next`;
- a request with a tag that no longer matches gets the "changed, read
  again from page 1" answer;
- any effect of the read is recorded only at the last page.

Its own design and the tool table in [AI.md](../../AI.md#mcp-tools) name
the tool's result fields; the paging fields and their meaning stay here.
