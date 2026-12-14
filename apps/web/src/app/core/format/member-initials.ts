/**
 * The two letters shown in a member's avatar: from the name they gave ("Karim Adel" → KA), and
 * from the email only when there is no name. An avatar that disagrees with the name next to it
 * reads as someone else's account (PPS-296).
 */
export function memberInitials(
  displayName: string | null | undefined,
  email: string | null | undefined,
): string {
  const words = (displayName ?? '').trim().split(/\s+/).filter(Boolean);
  if (words.length > 0) {
    const first = firstLetter(words[0]);
    const second = words.length > 1 ? firstLetter(words[words.length - 1]) : secondLetter(words[0]);
    return (first + second).toLocaleUpperCase();
  }
  const local = (email ?? '').trim();
  return local ? Array.from(local).slice(0, 2).join('').toLocaleUpperCase() : 'U';
}

// Array.from splits by code point, so a name in any script yields whole letters.
function firstLetter(word: string): string {
  return Array.from(word)[0] ?? '';
}

function secondLetter(word: string): string {
  return Array.from(word)[1] ?? '';
}
