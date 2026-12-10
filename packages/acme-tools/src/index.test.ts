import { describe, expect, it } from "vitest";

import {
  buildRequest,
  ManifestError,
  isPreview,
  parseManifest,
  refusal,
  tools,
  type ManifestTool,
} from "./index";

const ARCHIVE_NOTE: ManifestTool = {
  name: "archive_note",
  description: "Archive a note so no one reads it again.",
  input_schema: {
    type: "object",
    properties: {
      note_id: { type: "string" },
      reason: { type: "string" },
      confirmation: { anyOf: [{ type: "string" }, { type: "null" }] },
      limit: { type: "integer" },
    },
    required: ["note_id"],
  },
  who_may_call: ["admin"],
  asks_first: true,
  withheld_words: false,
  service: "notes",
  method: "POST",
  path: "/rest/notes/notes/{note_id}/archive",
  path_params: ["note_id"],
  query_params: ["limit"],
  body_fields: ["reason", "confirmation"],
};

describe("parseManifest", () => {
  it("reads a manifest entry", () => {
    expect(parseManifest({ tools: [ARCHIVE_NOTE] })).toEqual([ARCHIVE_NOTE]);
  });

  it("refuses a tool no one may call", () => {
    expect(() =>
      parseManifest({ tools: [{ ...ARCHIVE_NOTE, who_may_call: [] }] }),
    ).toThrow(ManifestError);
  });

  it("refuses an unknown role", () => {
    expect(() =>
      parseManifest({ tools: [{ ...ARCHIVE_NOTE, who_may_call: ["owner"] }] }),
    ).toThrow(ManifestError);
  });

  it("refuses a tool without its asks_first flag", () => {
    const { asks_first: _, ...withoutFlag } = ARCHIVE_NOTE;
    expect(() => parseManifest({ tools: [withoutFlag] })).toThrow(
      ManifestError,
    );
  });

  it("refuses a required field the input schema does not define", () => {
    const tool = {
      ...ARCHIVE_NOTE,
      input_schema: { ...ARCHIVE_NOTE.input_schema, required: ["missing"] },
    };
    expect(() => parseManifest({ tools: [tool] })).toThrow(ManifestError);
  });

  it("refuses a name declared twice", () => {
    expect(() =>
      parseManifest({ tools: [ARCHIVE_NOTE, ARCHIVE_NOTE] }),
    ).toThrow(ManifestError);
  });

  it("refuses a manifest without a tools list", () => {
    expect(() => parseManifest({})).toThrow(ManifestError);
  });
});

describe("tools", () => {
  it("reads the committed manifest", () => {
    expect(Array.isArray(tools())).toBe(true);
  });
});

describe("buildRequest", () => {
  it("fills the path, the query and the body from the input", () => {
    expect(
      buildRequest(ARCHIVE_NOTE, {
        note_id: "note 1",
        limit: 5,
        reason: "Stale",
        confirmation: null,
      }),
    ).toEqual({
      method: "POST",
      path: "/rest/notes/notes/note%201/archive?limit=5",
      body: { reason: "Stale", confirmation: null },
    });
  });

  it("leaves out body fields the input does not give", () => {
    expect(buildRequest(ARCHIVE_NOTE, { note_id: "n" })).toEqual({
      method: "POST",
      path: "/rest/notes/notes/n/archive",
      body: {},
    });
  });

  it("names a missing path parameter", () => {
    expect(buildRequest(ARCHIVE_NOTE, {})).toBe(
      "The tool input is missing note_id.",
    );
  });

  it("sends no body to a tool that takes none", () => {
    expect(
      buildRequest(
        { ...ARCHIVE_NOTE, method: "GET", body_fields: [] },
        { note_id: "n" },
      ),
    ).toEqual({
      method: "GET",
      path: "/rest/notes/notes/n/archive",
    });
  });
});

describe("refusal", () => {
  it("reads the detail a route refused with", () => {
    expect(refusal(JSON.stringify({ detail: "Only an admin may." }))).toBe(
      "Only an admin may.",
    );
  });

  it("keeps a structured detail as JSON", () => {
    expect(refusal(JSON.stringify({ detail: [{ loc: ["body"] }] }))).toBe(
      '[{"loc":["body"]}]',
    );
  });

  it("returns a body that is not JSON as it came", () => {
    expect(refusal("Bad gateway")).toBe("Bad gateway");
    expect(refusal("")).toBe("The tool failed.");
  });
});

describe("isPreview", () => {
  it("recognises the preview an asks-first route answers with", () => {
    expect(isPreview({ preview: { title: "x" }, confirmation: "t" })).toBe(
      true,
    );
    expect(isPreview({ preview: { title: "x" } })).toBe(false);
    expect(isPreview({ id: "note-1" })).toBe(false);
    expect(isPreview(null)).toBe(false);
  });
});
