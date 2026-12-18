# Paged answers

**Status: Not built.** No Legion tool pages its answer yet. This file is
the one rule every read tool follows when it returns text or a list that
can grow, so each tool does not invent its own.

## Why pages

An agent reads a tool answer into its context, and agent clients cut or
refuse answers above their own output limits. Those limits differ by
client and change between versions. If Legion keeps every answer below one
budget it controls, a reader gets the whole answer in every client and
Legion no longer needs to check each client's limit.

A long answer split into pages also needs a way to tell whether the source
changed between two pages. Legion already stamps every change of its
state with a [tag](coordination.md#tags), so the pages reuse it.

## The budget

Legion measures a page in characters and counts two characters for each
token.

- The default budget is 20,000 tokens, which is 40,000 characters.
- A caller may ask for smaller pages with `max_tokens`. Legion keeps the
  value between a fixed minimum and 20,000, so a caller cannot ask for
  larger pages than the default.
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
`tags` that strategy reads already return. Each change to Legion's state
gets a new tag that is larger than every earlier one, so the newest tag
among the files a read covers changes whenever any of them changes. That
newest tag is the page tag.

## Reading every page

```mermaid
sequenceDiagram
    participant Reader
    participant Tool as Read tool
    Reader->>Tool: read (page 1)
    Tool-->>Reader: page 1 of 2, tag hp5ydxf1da, next
    Reader->>Tool: read (page 2, tag hp5ydxf1da)
    alt source unchanged
        Tool-->>Reader: page 2 of 2, tag hp5ydxf1da, next empty
        Note over Reader,Tool: the read is complete
    else source changed
        Tool-->>Reader: changed, read again from page 1
    end
```

1. Ask for page 1, or leave `page` out. Page 1 needs no tag.
2. For each following page, send `page` and the `tag` from the previous
   page. Follow `next` until it is empty.
3. If the source changed since that tag, Legion answers that it changed
   and says to read again from page 1. It does not mix pages from two
   versions.

A read counts only when the reader reaches the last page under one tag.
Anything Legion records about a read, such as the context tool's last
complete read, is recorded only then.

## Where it applies

**Not built.** These planned reads in the
[tools by noun](commands.md#tools-by-noun) design use this rule:
`context` with `view`, `goals`, `backlog`, `activity` and `status`.

Today some reads use their own fixed bounds instead: the takeover brief
returns up to 50 items per list with `partial` and `full_read`, and
previews each file up to 16 KiB; `progress` returns the last 64 KiB of
member output.

## Adding a paged tool

A new read tool that returns text or a list that can grow:

1. accepts optional `page`, `tag` and `max_tokens` inputs;
2. builds its whole answer and the tag from one snapshot of its source;
3. cuts the answer by this budget between lines or items and returns
   `page`, `pages`, `tag` and `next` in `data`;
4. answers "changed, read again from page 1" when a request's tag no
   longer matches the source;
5. records any effect of the read only at the last page.

Its own design and the tool table in [AI.md](../../AI.md#mcp-tools) name
the tool's result fields; the paging fields and their meaning stay here.
