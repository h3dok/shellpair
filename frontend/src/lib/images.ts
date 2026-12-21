/** Pasted images → data URLs the chat can send (and the agent's model can read). */

import { newId } from "@/lib/utils";

export type PreparedImage = {
  id: string;
  filename: string;
  mediaType: string;
  /** `data:` URL; this is what goes into the message as a file part. */
  url: string;
};

export const ALLOWED_IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp", "image/gif"];
/** Claude resizes anything larger than this on its side anyway, so don't upload the pixels. */
const MAX_EDGE = 1568;
const MAX_RAW_BYTES = 25 * 1024 * 1024;
/** Small enough to send untouched (keeps a crisp PNG screenshot as it is). */
const KEEP_AS_IS_BYTES = 1_200_000;
export const MAX_IMAGES = 5;

export function isImageFile(file: File): boolean {
  return file.type.startsWith("image/");
}

function readDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as string);
    reader.onerror = () => reject(reader.error ?? new Error("Could not read the image."));
    reader.readAsDataURL(blob);
  });
}

function extensionOf(mediaType: string): string {
  return mediaType.split("/")[1]?.replace("jpeg", "jpg") ?? "png";
}

/** Validates, downsizes if needed, and encodes one image. Throws a user-readable Error. */
export async function prepareImage(file: File): Promise<PreparedImage> {
  if (!ALLOWED_IMAGE_TYPES.includes(file.type)) {
    throw new Error(`${file.type || "This file type"} is not supported (use PNG, JPEG, WebP or GIF).`);
  }
  if (file.size > MAX_RAW_BYTES) throw new Error("The image is larger than 25 MB.");

  let blob: Blob = file;
  if (file.type !== "image/gif") {
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, MAX_EDGE / Math.max(bitmap.width, bitmap.height));
    if (scale < 1 || file.size > KEEP_AS_IS_BYTES) {
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(bitmap.width * scale));
      canvas.height = Math.max(1, Math.round(bitmap.height * scale));
      canvas.getContext("2d")?.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      // JPEG stays JPEG; everything else becomes WebP (the browser falls back to PNG if it can't).
      const target = file.type === "image/jpeg" ? "image/jpeg" : "image/webp";
      const encoded = await new Promise<Blob | null>((resolve) =>
        canvas.toBlob(resolve, target, 0.9),
      );
      if (encoded && ALLOWED_IMAGE_TYPES.includes(encoded.type)) blob = encoded;
    }
    bitmap.close();
  }

  const mediaType = blob.type || file.type;
  return {
    id: newId(),
    // Pasted screenshots arrive as a generic "image.png".
    filename: file.name && file.name !== "image.png" ? file.name : `pasted-image.${extensionOf(mediaType)}`,
    mediaType,
    url: await readDataUrl(blob),
  };
}
