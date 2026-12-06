/**
 * RT-001: Content-Security-Policy for app pages. Only `img-src` is restricted (scripts/styles are untouched), so even an
 * image that slipped past the server-side sanitiser cannot beacon data out. The object store's public origin
 * (`S3_PUBLIC_ENDPOINT_URL`, presigned image previews) is the only extra image source.
 */
export function imageCsp(objectStoreUrl: string | undefined = process.env.S3_PUBLIC_ENDPOINT_URL): string {
  const sources = ["'self'", "data:", "blob:"];
  if (objectStoreUrl) {
    try {
      const u = new URL(objectStoreUrl);
      if (u.protocol === "http:" || u.protocol === "https:") sources.push(u.origin);
    } catch {
      // not a URL: no extra source
    }
  }
  return `img-src ${sources.join(" ")}`;
}
