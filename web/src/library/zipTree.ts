export interface ZipEntry {
  path: string;
  name: string;
  type: "image" | "video" | "zip" | "folder" | "other";
  ext: string;
  size_bytes: number;
  compressed_size: number;
  is_dir: boolean;
  encrypted: boolean;
}

export interface ZipVirtualFolder {
  name: string;
  subpath: string;
  fileCount: number;
  totalBytes: number;
}

export interface ZipBreadcrumb {
  label: string;
  subpath: string;
}

export interface ZipFolderListing {
  folders: ZipVirtualFolder[];
  files: ZipEntry[];
  breadcrumbs: ZipBreadcrumb[];
}

function normalizePath(raw: string): string[] {
  return raw
    .replaceAll("\\", "/")
    .split("/")
    .filter((part) => part.length > 0 && part !== "." && part !== "..");
}

function naturalCompare(a: string, b: string): number {
  return a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });
}

export function listZipSubpath(entries: ZipEntry[], subpath: string): ZipFolderListing {
  const prefix = normalizePath(subpath);
  const folderStats = new Map<string, { name: string; subpath: string; fileCount: number; totalBytes: number }>();
  const files: ZipEntry[] = [];

  for (const entry of entries) {
    const parts = normalizePath(entry.path);
    if (parts.length <= prefix.length) continue;
    let matches = true;
    for (let i = 0; i < prefix.length; i += 1) {
      if (parts[i] !== prefix[i]) {
        matches = false;
        break;
      }
    }
    if (!matches) continue;

    const childName = parts[prefix.length];
    if (!childName) continue;
    const isDirectFile = parts.length === prefix.length + 1 && !entry.is_dir;
    if (isDirectFile) {
      files.push(entry);
    } else {
      const childSubpath = [...prefix, childName].join("/");
      const current = folderStats.get(childName) ?? {
        name: childName,
        subpath: childSubpath,
        fileCount: 0,
        totalBytes: 0,
      };
      if (!entry.is_dir) {
        current.fileCount += 1;
        current.totalBytes += entry.size_bytes;
      }
      folderStats.set(childName, current);
    }
  }

  const folders = [...folderStats.values()].sort((a, b) => naturalCompare(a.name, b.name));
  files.sort((a, b) => naturalCompare(a.name, b.name));

  const breadcrumbs: ZipBreadcrumb[] = prefix.map((part, i) => ({
    label: part,
    subpath: prefix.slice(0, i + 1).join("/"),
  }));

  return { folders, files, breadcrumbs };
}
