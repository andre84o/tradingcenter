export function providerDotClass(provider?: string | null, fallbackName?: string): string {
  const p = (provider ?? "").toLowerCase();

  if (p.includes("deepseek"))
    return "bg-cyan-400 shadow-[0_0_5px_2px_rgba(34,211,238,0.45)]";
  if (p.includes("claude") || p.includes("anthropic"))
    return "bg-orange-400 shadow-[0_0_5px_2px_rgba(251,146,60,0.45)]";
  if (p.includes("openai"))
    return "[background:conic-gradient(from_0deg,#000000,#ffffff,#000000)] shadow-[0_0_6px_2px_rgba(255,255,255,0.3)]";
  if (p.includes("kimi") || p.includes("moonshot"))
    return "[background:conic-gradient(from_0deg,#000000,#3b82f6,#ffffff,#3b82f6,#000000)] shadow-[0_0_6px_2px_rgba(59,130,246,0.45)]";
  if (p.includes("gemini") || p.includes("google"))
    return "[background:conic-gradient(from_0deg,#4285F4,#EA4335,#FBBC05,#34A853,#4285F4)] shadow-[0_0_6px_2px_rgba(66,133,244,0.45)]";
  if (p.includes("grok") || p.includes("xai"))
    return "bg-orange-400 shadow-[0_0_5px_2px_rgba(251,146,60,0.45)]";
  if (p.includes("python"))
    return "bg-fuchsia-400 shadow-[0_0_5px_2px_rgba(232,121,249,0.45)]";

  // hash-based fallback for unknown providers
  const base = (fallbackName ?? "x").split("·")[0].trim();
  let h = 0;
  for (let i = 0; i < base.length; i++) h = (h * 31 + base.charCodeAt(i)) & 0xffff;
  const palette = [
    "bg-cyan-400 shadow-[0_0_5px_2px_rgba(34,211,238,0.45)]",
    "bg-violet-400 shadow-[0_0_5px_2px_rgba(167,139,250,0.45)]",
    "bg-emerald-400 shadow-[0_0_5px_2px_rgba(52,211,153,0.45)]",
    "bg-rose-400 shadow-[0_0_5px_2px_rgba(251,113,133,0.45)]",
    "bg-sky-400 shadow-[0_0_5px_2px_rgba(56,189,248,0.45)]",
    "bg-pink-400 shadow-[0_0_5px_2px_rgba(244,114,182,0.45)]",
  ];
  return palette[h % palette.length];
}
