export function displayLiabilityFact<T>(
  value: T | null | undefined,
  render: (knownValue: T) => string,
): string {
  return value === null || value === undefined ? 'UNKNOWN' : render(value)
}
