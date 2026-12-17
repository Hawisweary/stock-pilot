/** 后端文字里夹着半角标点,给人看之前换成全角。数字里的千分位、小数、时间不动 */
export function zh(s: string | null | undefined): string {
  if (!s) return "";
  return s
    .replace(/\(([^()]*[一-鿿][^()]*)\)/g, "（$1）")
    .replace(/(?<!\d),\s*|,(?!\d{3}(?!\d))\s*/g, "，")
    .replace(/;\s*/g, "；")
    .replace(/(?<=[一-鿿）]):\s*|:(?=[一-鿿])/g, "：")
    .replace(/(?<=[一-鿿）])\?/g, "？")
    .replace(/"([^"]*)"/g, "“$1”")
    .replace(/ · /g, "，");
}
