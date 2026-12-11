import { ApiError, type createClient } from '../shared/http';

type UploadReceipt = { upload_id: string };
type UploadPart = { offset: number; receipt?: UploadReceipt | null };
type UploadClient = Pick<ReturnType<typeof createClient>, 'getToken' | 'get' | 'post'>;

const PART_BYTES = 48 * 1024 * 1024;
const pending = new WeakMap<File, { token: string; key: string }>();

export async function uploadManualMaterial(file: File, http: UploadClient, base: string): Promise<string> {
  if (file.size <= PART_BYTES) {
    const form = new FormData();
    form.append('file', file, file.name);
    try {
      return (await http.post<UploadReceipt>('/uploads', form)).upload_id;
    } catch (error) {
      if (error instanceof ApiError && error.status === 413) {
        throw new ApiError(413, '素材文件超过上传限制，请缩小文件后重试。');
      }
      throw error;
    }
  }

  const token = http.getToken();
  const checkSession = () => {
    if (!token || http.getToken() !== token) throw new ApiError(401, '登录已变更，请重新上传。');
  };
  checkSession();
  let attempt = pending.get(file);
  if (!attempt || attempt.token !== token) {
    const key = Array.from(crypto.getRandomValues(new Uint8Array(32)), byte =>
      byte.toString(16).padStart(2, '0')).join('');
    attempt = { token, key };
    pending.set(file, attempt);
  }
  const path = '/uploads/material-parts/' + attempt.key;
  let part = await http.get<UploadPart>(path, { timeoutMs: 15_000 });
  while (!part.receipt && part.offset < file.size) {
    checkSession();
    const offset = part.offset;
    const end = Math.min(offset + PART_BYTES, file.size);
    const form = new FormData();
    form.append('file', file.slice(offset, end), file.name);
    const response = await fetch(base + path, {
      method: 'POST', body: form, signal: AbortSignal.timeout(180_000),
      headers: {
        Authorization: 'Bearer ' + token,
        'X-KPOS-Upload-Size': String(file.size),
        'X-KPOS-Upload-Offset': String(offset),
      },
    }).catch(() => { throw new ApiError(408, '分段上传中断，请再次点击生成继续上传。'); });
    const body = await response.json().catch(() => null);
    if (!response.ok) throw new ApiError(response.status,
      body?.message || body?.error || '素材上传失败，请再次点击生成。');
    if (!body?.receipt && body?.offset !== end) {
      throw new ApiError(409, '素材上传进度异常，请再次点击生成。');
    }
    part = body;
  }
  checkSession();
  if (!part.receipt?.upload_id) throw new ApiError(409, '服务器尚未确认素材，请再次点击生成。');
  return part.receipt.upload_id;
}
