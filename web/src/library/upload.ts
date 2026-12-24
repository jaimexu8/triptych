import { ApiError, postBytes, type UploadHooks } from "../api";

export interface Uploaded {
  media_id: number;
  name: string;
  batch_id: string;
}

export interface LibraryCopy {
  id: number;
  name: string;
  rel_path: string;
}

export interface DuplicateUpload {
  file: File;
  copies: LibraryCopy[];
}

export interface UploadSummary {
  uploaded: string[];
  failed: { name: string; reason: string }[];
  duplicates: DuplicateUpload[];
  batchId: string | null;
  cancelled: boolean;
}

export interface UploadProgress {
  name: string;
  sent: number;
  size: number;
  position: number;
  count: number;
}

export class DuplicateUploadError extends Error {
  constructor(
    message: string,
    readonly copies: LibraryCopy[],
  ) {
    super(message);
  }
}

export type SendFile = (
  folderId: number,
  file: File,
  batchId: string | null,
  allowDuplicate: boolean,
  hooks: UploadHooks,
) => Promise<Uploaded>;

const sendFile: SendFile = async (folderId, file, batchId, allowDuplicate, hooks) => {
  try {
    return await postBytes<Uploaded>(
      `/api/folders/${String(folderId)}/upload`,
      { name: file.name, mtime: file.lastModified || null, batch_id: batchId, allow_duplicate: allowDuplicate ? "true" : null },
      file,
      hooks,
    );
  } catch (err: unknown) {
    if (err instanceof ApiError && err.status === 409) {
      const body = (await err.response.json()) as { copies: LibraryCopy[] };
      throw new DuplicateUploadError(err.message, body.copies);
    }
    throw err;
  }
};

export interface UploadOptions {
  allowDuplicates?: boolean;
  batchId?: string | null;
  send?: SendFile;
  signal?: AbortSignal;
  onProgress?: (progress: UploadProgress) => void;
  onUploaded?: () => void;
}

export async function uploadFiles(folderId: number, files: File[], options: UploadOptions = {}): Promise<UploadSummary> {
  const { allowDuplicates = false, send = sendFile, signal = new AbortController().signal, onProgress, onUploaded } = options;
  const summary: UploadSummary = { uploaded: [], failed: [], duplicates: [], batchId: options.batchId ?? null, cancelled: false };
  for (const [i, file] of files.entries()) {
    const report = (sent: number) => {
      onProgress?.({ name: file.name, sent: Math.min(sent, file.size), size: file.size, position: i + 1, count: files.length });
    };
    report(0);
    try {
      const result = await send(folderId, file, summary.batchId, allowDuplicates, { onProgress: report, signal });
      summary.batchId ??= result.batch_id;
      summary.uploaded.push(result.name);
      onUploaded?.();
    } catch (err: unknown) {
      if (signal.aborted) {
        summary.cancelled = true;
        break;
      }
      if (err instanceof DuplicateUploadError) summary.duplicates.push({ file, copies: err.copies });
      else summary.failed.push({ name: file.name, reason: err instanceof Error ? err.message : "upload failed" });
    }
  }
  return summary;
}

export function hasFiles(dt: DataTransfer): boolean {
  return dt.types.includes("Files");
}

const UPLOAD_EXTS = ["jpg", "jpeg", "png", "webp", "gif", "heic", "heif", "avif", "mp4", "m4v", "mov", "webm", "mkv", "avi", "zip", "pdf"];

export const UPLOAD_ACCEPT = UPLOAD_EXTS.map((ext) => `.${ext}`).join(",");
