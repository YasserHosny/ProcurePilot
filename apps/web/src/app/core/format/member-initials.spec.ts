import { memberInitials } from './member-initials';

describe('memberInitials', () => {
  it('uses the first and last word of the name', () => {
    expect(memberInitials('Karim Adel', 'ya@example.com')).toBe('KA');
    expect(memberInitials('  mona  el  saeed ', 'x@example.com')).toBe('MS');
  });

  it('uses the first two letters of a one-word name', () => {
    expect(memberInitials('Karim', 'ya@example.com')).toBe('KA');
    expect(memberInitials('K', 'ya@example.com')).toBe('K');
  });

  it('keeps whole letters for an Arabic name', () => {
    expect(memberInitials('كريم عادل', 'ya@example.com')).toBe('كع');
  });

  it('falls back to the email when there is no name', () => {
    expect(memberInitials(null, 'buyer@example.com')).toBe('BU');
    expect(memberInitials('   ', 'buyer@example.com')).toBe('BU');
  });

  it('shows a placeholder when there is neither', () => {
    expect(memberInitials(undefined, undefined)).toBe('U');
  });
});
