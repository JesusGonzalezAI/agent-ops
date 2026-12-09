/**
 * Compress huge bash outputs with a tiny auxiliary model BEFORE they enter the pi session
 * history, so the big model's context does not fill up (fewer re-sends, compaction later or never).
 *
 * Conservative on purpose:
 *   - only `bash` results, only if they succeeded, only above TRIGGER_CHARS
 *   - the first KEEP_HEAD and last KEEP_TAIL lines are left verbatim
 *   - the aux model is asked to keep errors, warnings, diffs, numbers and paths
 *   - any failure passes the original result through untouched
 *
 * Derived from `ling-tiny-triage.ts` in aic0d3r/local-ai-harness (formerly
 * qwen38-strix-halo-harness), MIT License, Copyright (c) 2026 aic0d3r. See ../NOTICE.
 * Changes: aux model through a provider declared in models.json (`llamacpp-tiny`, model
 * `fast`); a different prompt (data first, rules last, line cap, no copying); a guard that
 * discards a "summary" that is really a transcription.
 */

import { uuidv7 } from "@earendil-works/pi-ai";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const AUX_PROVIDER = "llamacpp-tiny";
const AUX_MODEL = "fast";
// Only used when the session runs on a local model (see fast-compaction.ts).
const LOCAL_PROVIDER = process.env.PI_FAST_LOCAL_PROVIDER ?? "llama-swap";
const TRIGGER_CHARS = 6000;   // only compress above this
const KEEP_HEAD = 10;         // head lines kept verbatim
const KEEP_TAIL = 20;         // tail lines kept verbatim
const MAX_LINES = 14;        // line cap requested from the model
// Safety net against a measured failure: if the "summary" is bigger than this fraction of
// the original, or starts with the exact beginning of the original, it is a TRANSCRIPTION
// and is discarded.
const RATIO_MAX = 0.6;

/** Is the summary just the input copied back? Compared without whitespace because the
 *  model sometimes reformats while transcribing. */
function transcribe(entrada: string, salida: string): boolean {
	const apreta = (s: string) => s.replace(/\s+/g, "").slice(0, 150);
	const cabeza = apreta(entrada);
	return cabeza.length > 0 && apreta(salida).includes(cabeza);
}

export default function (pi: ExtensionAPI) {
	pi.on("tool_result", async (event, ctx) => {
		if (ctx.model?.provider !== LOCAL_PROVIDER) return; // local models only
		if (event.toolName !== "bash") return;
		if (event.isError) return;

		// event.content may be text or a list of content blocks
		let content: string | null = null;
		if (typeof event.content === "string") content = event.content;
		else if (Array.isArray(event.content)) {
			const text = event.content
				.map((c: any) => (c && typeof c === "object" && typeof c.text === "string" ? c.text : ""))
				.join("\n");
			if (text.trim()) content = text;
		}
		if (!content || content.length < TRIGGER_CHARS) return;

		const model = ctx.modelRegistry.find(AUX_PROVIDER, AUX_MODEL);
		if (!model) return; // no provider: no triage, no noise

		const lines = content.split("\n");
		const head = lines.slice(0, KEEP_HEAD).join("\n");
		const tail = lines.slice(-KEEP_TAIL).join("\n");
		const middle = lines.slice(KEEP_HEAD, -KEEP_TAIL).join("\n");

		ctx.ui.notify(
			`Triage: compressing bash result (${content.length.toLocaleString()} chars) with ${AUX_MODEL}...`,
			"info",
		);

		const summaryMessages = [
			{
				role: "user" as const,
				content: [
					{
						type: "text" as const,
						// Prompt, measured on a private corpus of 4 real outputs (9 required facts). The
						// upstream prompt (instructions first, "Extract EVERYTHING load-bearing / Preserve
						// verbatim") kept 1 of 9 with two different small models: asked to preserve and keep
						// the order, a small model TRANSCRIBES the input, spends its output budget on the
						// beginning and never reaches the end, where the errors are. This version kept 8 of 9.
						// What changed: data FIRST, rules last, a line cap, copying forbidden, and an explicit
						// demand to read to the end. In English on purpose: in other languages the model
						// distorts words from the content.
						text: `<terminal-output>
${middle}
</terminal-output>

The terminal output above is too long for the agent's context: your notes will replace it.

Write what it says as at most ${MAX_LINES} short lines.
- Do NOT copy or continue the output above, and do NOT repeat these instructions.
- Read to the very END: errors, warnings, failed tests and totals are usually last and matter most.
- Keep exact, never reword: error messages, file paths, line numbers, test counts, amounts, dates, IDs, and diff lines.
- Never write the same line twice; if something repeats, one line saying what it is and how many times.
- No prose, no opinions, nothing that is not in the output above.

Notes:`,
					},
				],
				timestamp: Date.now(),
			},
		];

		try {
			const response = await ctx.modelRegistry.complete(
				model,
				{ messages: summaryMessages },
				{
					maxTokens: 2048,
					signal: ctx.signal,
					cacheRetention: "none",
					sessionId: uuidv7(),
				},
			);

			const compressed = response.content
				.filter((c): c is { type: "text"; text: string } => c.type === "text")
				.map((c) => c.text)
				.join("\n")
				.trim();

			if (!compressed) return; // empty: keep the original
			if (compressed.length > middle.length * RATIO_MAX || transcribe(middle, compressed)) {
				// Not compressed: the whole original is better than an equally long, altered text.
				ctx.ui.notify(`Triage: ${AUX_MODEL} did not compress (it transcribed), keeping the original`, "warning");
				return;
			}

			const newContent = [
				head,
				`[triage: middle compressed by ${AUX_MODEL}; original length ${content.length} chars]`,
				compressed,
				tail,
			].join("\n");

			return {
				content: [{ type: "text", text: newContent }],
				usage: response.usage,
			};
		} catch {
			return; // any failure: the original passes
		}
	});
}
