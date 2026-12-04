/** Trim fractional trailing zeroes without converting a decimal string to a JS number. */
export function trimDecimal(value: string): string {
  return value.includes('.') ? value.replace(/0+$/, '').replace(/\.$/, '') : value;
}

/** Whether two plain decimal strings are the same number, exactly ("319" and "319.0000" are). */
export function sameDecimal(a: string, b: string): boolean {
  const canonical = (value: string) => trimDecimal(value.trim()).replace(/^0+(?=\d)/, '');
  return canonical(a) === canonical(b);
}
