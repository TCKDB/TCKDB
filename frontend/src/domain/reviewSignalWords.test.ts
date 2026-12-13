import { describe, expect, it } from "vitest"
import {
    approvalRuleSentence,
    checkNameWords,
    checkOutcomeWords,
    eventKindWords,
    sampleReasonWords,
    sampleRuleWords,
} from "./reviewSignalWords"

describe("scientific check names", () => {
    it.each([
        ["gibbs_self_consistency", "Gibbs energy identity"],
        ["thermo_outlier_comparison", "Formation enthalpy against the entry's other values"],
        ["formation_0k_298k_consistency", "0 K and 298 K formation enthalpies"],
        ["kinetics_outlier_comparison", "Rate coefficient against the entry's other rates"],
        ["isotope_identity_consistency", "Isotope identity"],
        ["wide_basin_consistency", "Conformer basin width"],
    ])("%s reads %s", (token, words) => {
        expect(checkNameWords(token)).toBe(words)
    })

    it("an unknown check reads as words, never as the bare token", () => {
        expect(checkNameWords("future_check_runner")).toBe("Scientific check: future check runner")
    })
})

describe("outcomes, reasons, rules and events", () => {
    it("words each known outcome", () => {
        expect(checkOutcomeWords("passed")).toBe("passed")
        expect(checkOutcomeWords("finding")).toBe("found a disagreement")
        expect(checkOutcomeWords("not_judged")).toBe("not judged (outside what it checks)")
        expect(checkOutcomeWords("not_run")).toBe("not run")
        expect(checkOutcomeWords("some_new_outcome")).toBe("some new outcome")
    })

    it("words each sample reason and rule", () => {
        expect(sampleReasonWords("full_review")).toBe("every record must be checked")
        expect(sampleReasonWords("flagged")).toBe("flagged")
        expect(sampleReasonWords("sampled")).toBe("in the fixed sample")
        expect(sampleReasonWords("brand_new")).toBe("brand new")
        expect(sampleRuleWords("full_review")).toBe("Every record")
        expect(sampleRuleWords("flagged_and_sample")).toBe("Flagged records and a fixed sample")
        expect(sampleRuleWords("another_rule")).toBe("another rule")
    })

    it("words each event kind", () => {
        expect(eventKindWords("created")).toBe("Review row created")
        expect(eventKindWords("status_change")).toBe("Status changed")
        expect(eventKindWords("basis_change")).toBe("Evidence basis changed")
        expect(eventKindWords("checked")).toBe("Marked checked")
        expect(eventKindWords("odd_kind")).toBe("odd kind")
    })
})

describe("the rule sentence is built from the payload", () => {
    const base = {
        rule: "flagged_and_sample",
        full_review_below: 20,
        sample_floor: 5,
        reviewable_count: 25,
        flagged_count: 1,
        unflagged_count: 24,
        sample_size: 5,
    }

    it("states the thresholds the server sent, not fixed ones", () => {
        const text = approvalRuleSentence({ ...base, full_review_below: 30, sample_floor: 8, sample_size: 8 })
        expect(text).toContain("30 or more")
        expect(text).toContain("sample of 8")
        expect(text).toContain("fewer than 8")
        expect(text).not.toContain("20")
        expect(text).toContain("1 flagged")
        expect(text).toContain("24 unflagged")
    })

    it("says every record is checked below the threshold", () => {
        const text = approvalRuleSentence({ ...base, rule: "full_review", reviewable_count: 4, flagged_count: 0, unflagged_count: 4, sample_size: 0 })
        expect(text).toContain("fewer than 20")
        expect(text).toContain("every record must be checked")
    })
})
