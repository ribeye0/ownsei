export type TermLanguage = "zh" | "en";
export type TermEntry = {ja: string; zh?: string; en?: string; enabled: boolean};
export function readEntries(text: string, strict = true, field: TermLanguage = "zh"): TermEntry[] {
    const input: unknown = JSON.parse(text);
    const value = Array.isArray(input) ? input : input && typeof input === "object"
        ? Object.entries(input).map(([ja, translation]) => ({ja, [field]: translation, enabled: true})) : null;
    if (!value) throw new Error("術語表須為 JSON 陣列或對照物件");
    const seen = new Set<string>();
    return value.map(row => {
        if (!row || typeof row !== "object" || Object.keys(row).some(key => !["ja", field, "enabled"].includes(key)) ||
            typeof row.ja !== "string" || typeof row[field] !== "string" || (row.enabled !== undefined && typeof row.enabled !== "boolean"))
            throw new Error(field === "en" ? "英文術語須包含 ja、en 與選用的 enabled" : "每條術語須包含日文 ja、中文 zh，以及布林值 enabled");
        const ja = strict ? row.ja.trim() : row.ja, translation = strict ? row[field].trim() : row[field];
        if (strict && (!ja || !translation)) throw new Error("術語的原文與譯文不可空白");
        if (strict && seen.has(ja)) throw new Error("術語日文重複：" + ja);
        seen.add(ja);
        return {ja, [field]: translation, enabled: row.enabled ?? true};
    });
}
