import type { DecimalString } from '../api/types'

export function formatMoney(value: DecimalString | null | undefined, currency = 'CNY'): string {
  if (value === null || value === undefined || value === '') return '—'
  if (!/^-?\d+(\.\d+)?$/.test(value)) return '—'
  const negative = value.startsWith('-')
  const unsigned = negative ? value.slice(1) : value
  const [whole, fraction = ''] = unsigned.split('.')
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  const decimals = fraction.padEnd(2, '0').slice(0, Math.max(2, fraction.length))
  const symbol = currency === 'CNY' ? '¥' : `${currency} `
  return `${negative ? '-' : ''}${symbol}${grouped}.${decimals}`
}

export const isDecimalString = (value: unknown): value is DecimalString => typeof value === 'string' && /^-?\d+(\.\d+)?$/.test(value)
