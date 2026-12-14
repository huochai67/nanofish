import { asRecord, optionalNullableString, optionalSafeUrl, optionalString } from "@/app/utils/data-validation";

export interface ImageSearchResult {
  source: string;
  similarity: number | null;
  title: string;
  author: string;
  url: string;
  thumbnail: string;
  detail: string;
}

export interface ImageSearchData {
  image: string;
  results: ImageSearchResult[];
  errors: string[];
  notes: string[];
}

/** Empty or absent links are valid: several upstream sources expose no detail page. */
function optionalUrl(value: Record<string, unknown>, key: string): string | null {
  const url = optionalSafeUrl(value, key, key === "thumbnail" || key === "image");
  return url === undefined ? "" : url;
}

function optionalNotes(value: Record<string, unknown>): string[] | null {
  const notes = value.notes;
  if (notes === undefined) return [];
  if (!Array.isArray(notes) || notes.length > 20) return null;
  const parsed = notes.filter((note): note is string => typeof note === "string");
  return parsed.length === notes.length ? parsed : null;
}

function parseSearchResult(value: unknown): ImageSearchResult | null {
  const result = asRecord(value);
  if (!result) return null;

  const source = optionalString(result, "source");
  const title = optionalString(result, "title");
  const author = optionalString(result, "author");
  if (source === undefined || title === undefined || author === undefined) {
    return null;
  }

  const url = optionalUrl(result, "url");
  const thumbnail = optionalUrl(result, "thumbnail");
  if (url === null || thumbnail === null) return null;

  const similarity = result.similarity;
  if (similarity !== null && (typeof similarity !== "number" || !Number.isFinite(similarity) || similarity < 0 || similarity > 100)) {
    return null;
  }

  return { source, title, author, detail: optionalNullableString(result, "detail") ?? "", url, thumbnail, similarity };
}

export function parseImageSearchData(value: unknown): ImageSearchData | null {
  const data = asRecord(value);
  if (!data) return null;

  const image = optionalUrl(data, "image");
  const notes = optionalNotes(data);
  if (
    image === null ||
    notes === null ||
    !Array.isArray(data.results) ||
    data.results.length > 50 ||
    !Array.isArray(data.errors) ||
    data.errors.length > 20
  ) {
    return null;
  }

  const results = data.results.map(parseSearchResult);
  const errors = data.errors.filter((error): error is string => typeof error === "string");
  if (results.some((result) => result === null) || errors.length !== data.errors.length) {
    return null;
  }

  return { image, results: results as ImageSearchResult[], errors, notes };
}

export const MockImageSearchData: ImageSearchData = {
  image: "",
  results: [
    {
      source: "SauceNAO",
      similarity: 92.48,
      title: "Sample Illustration",
      author: "example artist",
      url: "https://www.pixiv.net/artworks/123456789",
      thumbnail: "",
      detail: "",
    },
    {
      source: "NH本子",
      similarity: 86.12,
      title: "Untitled artwork",
      author: "",
      url: "https://nhentai.net/g/123456/12/",
      thumbnail: "",
      detail: "第12页",
    },
  ],
  errors: [],
  notes: [],
};
