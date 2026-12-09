/** The licence words the site uses: a fixed map from the identifiers the archive sends. Anything else has no words. */
const LICENCE_LABELS: Readonly<Record<string, { label: string; href: string }>> = {
    "CC-BY-4.0": { label: "CC BY 4.0", href: "https://creativecommons.org/licenses/by/4.0/" },
    "CC-BY-NC-4.0": { label: "CC BY-NC 4.0 (non-commercial)", href: "https://creativecommons.org/licenses/by-nc/4.0/" },
}

export function licenceWords(identifier: string): { label: string; href: string } | null {
    return Object.hasOwn(LICENCE_LABELS, identifier) ? LICENCE_LABELS[identifier] : null
}

const NOTICE_WORDS: Readonly<Record<string, { flag: string; title: string }>> = {
    "orca-eula-2025-06": { flag: "Contains ORCA data", title: "ORCA notice" },
}

const GENERIC_NOTICE_WORDS = { flag: "Comes with a licence notice", title: "Licence notice" }

/** The flag on a record and the title of its notice; a key with no words of its own gets generic ones. */
export function noticeWords(key: string): { flag: string; title: string } {
    return Object.hasOwn(NOTICE_WORDS, key) ? NOTICE_WORDS[key] : GENERIC_NOTICE_WORDS
}

/** The id the notice for `key` carries on the page, so a record's flag can link to it. */
export function noticeAnchorId(key: string): string {
    return `licence-notice-${key}`
}

/** A notice's paragraphs: blank-line separated, each trimmed. */
export function noticeParagraphs(text: string): string[] {
    return text.split(/\n\s*\n/).map((paragraph) => paragraph.trim()).filter((paragraph) => paragraph !== "")
}
