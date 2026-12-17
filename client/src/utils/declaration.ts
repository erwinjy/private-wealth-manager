// Technical identifiers belong to the client, never to the household form.
export function localDateTime(now = new Date()) {
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 19)
}

export function declarationTime(value: string) {
  if (!/^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d)?$/.test(value)) throw Error('请选择完整的日期和时间。')
  const date = new Date(value)
  if (!Number.isFinite(date.getTime()) || localDateTime(date).slice(0, value.length) !== value) throw Error('日期或时间无效。')
  if (date.getTime() > Date.now()) throw Error('生效时间不能晚于现在；未来计划请填写目标日期。')
  return date.toISOString()
}

export function declarationIdentity(prefix: string) {
  return `${prefix}-${crypto.randomUUID()}`
}
