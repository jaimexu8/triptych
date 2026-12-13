import { postBytes } from "../api";

export interface Uploaded {
  media_id: number;
  name: string;
  batch_id: string;
}

export interface UploadSummary {
  uploaded: string[];
  failed: { name: string; reason: string }[];
  batchId: string | null;
}

export type SendFile = (folderId: number, file: File, batchId: string | null) => Promise<Uploaded>;

const sendFile: SendFile = (folderId, file, batchId) =>
  postBytes<Uploaded>(
    `/api/folders/${String(folderId)}/upload`,
    { name: file.name, mtime: file.lastModified || null, batch_id: batchId },
    file,
  );

export async function uploadFiles(folderId: number, files: File[], send: SendFile = sendFile): Promise<UploadSummary> {
  const summary: UploadSummary = { uploaded: [], failed: [], batchId: null };
  for (const file of files) {
    try {
      const result = await send(folderId, file, summary.batchId);
      summary.batchId ??= result.batch_id;
      summary.uploaded.push(result.name);
    } catch (err: unknown) {
      summary.failed.push({ name: file.name, reason: err instanceof Error ? err.message : "upload failed" });
    }
  }
  return summary;
}

export function hasFiles(dt: DataTransfer): boolean {
  return dt.types.includes("Files");
}

const UPLOAD_EXTS = ["jpg", "jpeg", "png", "webp", "gif", "heic", "heif", "avif", "mp4", "m4v", "mov", "webm", "mkv", "avi", "zip", "pdf"];

export const UPLOAD_ACCEPT = UPLOAD_EXTS.map((ext) => `.${ext}`).join(",");
