// Pure display helpers of the control room, kept apart so that they can be tested.

const PATH_PART = /[^\s"'/]*\//y;

/**
 * A command as it reads best on screen: a path longer than 24 characters keeps only its file name.
 * Linear: each path is scanned once, segment by segment, with no backtracking on runs of slashes.
 */
export function shortCommand(command) {
  const text = String(command);
  let out = "";
  let i = 0;
  while (i < text.length) {
    // a path is a run of `segment/` parts followed by a file name, inside one shell word
    PATH_PART.lastIndex = i;
    let end = i;
    while (PATH_PART.test(text)) end = PATH_PART.lastIndex;
    if (end === i) {
      // no slash before the end of this word: copy the word (or one separator) as it is
      let next = i;
      while (next < text.length && !/[\s"']/.test(text[next])) next += 1;
      next = Math.max(next, i + 1);
      out += text.slice(i, next);
      i = next;
      continue;
    }
    let nameEnd = end;
    while (nameEnd < text.length && !/[\s"'/]/.test(text[nameEnd])) nameEnd += 1;
    const name = text.slice(end, nameEnd);
    const path = text.slice(i, nameEnd);
    out += name && path.length > 24 ? `…/${name}` : path;
    i = nameEnd;
  }
  return out;
}

/** One line of at most `max` characters. */
export function oneLine(text, max = 90) {
  const line = String(text).replace(/\s+/g, " ").trim();
  return line.length > max ? `${line.slice(0, max - 1)}…` : line;
}
