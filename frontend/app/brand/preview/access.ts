// Preview access: when PREVIEW_ACCESS_KEY is set (it is for a shared demo link), the preview and
// its chat only open for a browser that came in through /brand/preview/enter?key=<key>.
export const PREVIEW_COOKIE = 'tryon_preview_key';

export function previewKeyOk(cookie: string | undefined): boolean {
  const key = process.env.PREVIEW_ACCESS_KEY;
  if (!key) return true;
  if (!cookie || cookie.length !== key.length) return false;
  let diff = 0;
  for (let i = 0; i < key.length; i++) diff |= key.charCodeAt(i) ^ cookie.charCodeAt(i);
  return diff === 0;
}
