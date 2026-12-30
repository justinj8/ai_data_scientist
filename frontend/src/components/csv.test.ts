import { describe, expect, it } from "vitest";
import { fileStem, toCsv } from "./csv";

describe("toCsv", () => {
  it("quotes values that would break a row or column", () => {
    expect(toCsv(["a", "b"], [["x,y", 'say "hi"'], ["line1\nline2", null], [1.5, true]])).toBe(
      'a,b\r\n"x,y","say ""hi"""\r\n"line1\nline2",\r\n1.5,true\r\n',
    );
  });
  it("keeps leading zeros and serializes objects", () => {
    expect(toCsv(["zip", "o"], [["02134", { k: 1 }]])).toBe('zip,o\r\n02134,"{""k"":1}"\r\n');
  });
});

describe("fileStem", () => {
  it("makes a safe file name", () => {
    expect(fileStem("Revenue by region / 2024!")).toBe("Revenue-by-region-2024");
    expect(fileStem("")).toBe("table");
  });
});
