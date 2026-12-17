/** User-selected local authorization file. No persistence, logging or auto-login. */
export function parseAuthorizationFile(text: string): { device: string; credential: string } {
  if (new TextEncoder().encode(text).length > 8192) throw new Error('授权文件超过安全大小限制。')
  let value: unknown
  try { value = JSON.parse(text) } catch { throw new Error('授权文件不是有效 JSON。') }
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('授权文件格式不正确。')
  const record = value as Record<string, unknown>
  const device = record.device_id, credential = record.device_credential
  if (typeof device !== 'string' || device.trim() !== device || device.length < 8 || device.length > 128 ||
      typeof credential !== 'string' || credential.trim() !== credential || credential.length < 32 || credential.length > 256) {
    throw new Error('文件缺少有效设备 ID 或授权凭据；请使用此实例签发的授权文件。')
  }
  return { device, credential }
}
