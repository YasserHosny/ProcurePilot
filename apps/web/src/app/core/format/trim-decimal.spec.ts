import { sameDecimal, trimDecimal } from './trim-decimal';

describe('trimDecimal', () => {
  for (const [value, expected] of [
    ['50.000000', '50'],
    ['12.500000', '12.5'],
    ['999999999999.999999', '999999999999.999999'],
    ['0.000000', '0'],
    ['100', '100'],
    ['0.000001', '0.000001'],
  ]) {
    it(`trims ${value} to ${expected} without losing precision`, () => {
      expect(trimDecimal(value)).toBe(expected);
    });
  }
});

describe('sameDecimal', () => {
  for (const [a, b, expected] of [
    ['319', '319.0000', true],
    ['058', '58.000000', true],
    ['0', '0.0000', true],
    ['2000000000000.0001', '2000000000000.0000', false],
    ['330', '319', false],
  ] as const) {
    it(`says ${a} and ${b} are ${expected ? '' : 'not '}the same`, () => {
      expect(sameDecimal(a, b)).toBe(expected);
    });
  }
});
