/**
 * Compact the pi session with a tiny auxiliary model instead of the working model.
 *
 * When pi decides to compact (automatically or with `/compact`), the summary is written
 * by `fast` (a small local model, ~6 GB) instead of the big one: reading the whole
 * session with the big model takes minutes, with the aux model seconds. If the provider
 * is missing or the call fails, control goes back to pi's normal compaction (nothing breaks).
 *
 * Derived from `ling-tiny-compaction.ts` in aic0d3r/local-ai-harness (formerly
 * qwen38-strix-halo-harness), MIT License, Copyright (c) 2026 aic0d3r. See ../NOTICE.
 * Changes: the aux model is not a loose llama-server on :8090; it is a provider declared
 * in `~/.pi/agent/models.json` (`llamacpp-tiny`, model `fast`, added by install.py); the
 * prompt puts the conversation first and the instructions last; it only runs when the
 * session itself uses a local provider.
 *
 * Install: install.py links this file into `~/.pi/agent/extensions/` (pi loads every .ts there).
 */

import { uuidv7 } from "@earendil-works/pi-ai";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { convertToLlm, serializeConversation } from "@earendil-works/pi-coding-agent";

const AUX_PROVIDER = "llamacpp-tiny";
const AUX_MODEL = "fast";
// The aux model is only used when the session itself runs on a local model (the pi
// provider that install.py calls `llama-swap` by default; change it if yours differs).
// With cloud models the normal pi compaction runs (the big model does it).
const LOCAL_PROVIDER = process.env.PI_FAST_LOCAL_PROVIDER ?? "llama-swap";

export default function (pi: ExtensionAPI) {
	pi.on("session_before_compact", async (event, ctx) => {
		if (ctx.model?.provider !== LOCAL_PROVIDER) return; // pi compacts, not `fast`
		const { preparation, signal } = event;
		const { messagesToSummarize, turnPrefixMessages, tokensBefore, firstKeptEntryId, previousSummary } = preparation;

		const model = ctx.modelRegistry.find(AUX_PROVIDER, AUX_MODEL);
		if (!model) {
			ctx.ui.notify(`[${AUX_MODEL}] provider not found, using default compaction`, "warning");
			return;
		}

		const allMessages = [...messagesToSummarize, ...turnPrefixMessages];
		ctx.ui.notify(
			`Compacting with ${AUX_MODEL}: ${allMessages.length} messages (~${tokensBefore.toLocaleString()} tokens)...`,
			"info",
		);

		const conversationText = serializeConversation(convertToLlm(allMessages));
		// Goes BEFORE the conversation so it cannot land in the middle of the instructions.
		const previousContext = previousSummary
			? `Previous session summary for context:\n${previousSummary}\n\n`
			: "";

		const summaryMessages = [
			{
				role: "user" as const,
				content: [
					{
						type: "text" as const,
						// Order: the conversation comes FIRST and the instructions LAST. With the rules
						// in front of the data, a small model tends to transcribe what it has in front of
						// it (measured on the sibling extension `fast-triage.ts`: 1 of 9 required facts
						// kept, against 8 of 9 with the data first). The six points are the upstream
						// ones: there is no question steering the summary, so the list IS the goal.
						// NOTE: this reorder is not measured for compaction itself (the 9-fact test is
						// about summarising a document, not a session); it is the same structural fix
						// applied for consistency.
						text: `${previousContext}<conversation>
${conversationText}
</conversation>

The conversation above is a coding session that no longer fits in context. Write the handoff document that the next turn will read INSTEAD of it. Capture:

1. Project goal and current state (what exists, what works)
2. Every file created/modified with its purpose and key exports/functions
3. Bugs encountered and their resolutions
4. Verification status: which checks passed, which failed
5. Exact next steps for continuation
6. Critical constraints and API details future turns must know

Be precise with names and paths; keep commands, paths and numbers exact; do not invent anything not present in the session. Do not copy the conversation back: write the document.

Handoff:`,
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
					maxTokens: 4096,
					signal,
					cacheRetention: "none",
					sessionId: uuidv7(),
				},
			);

			const summary = response.content
				.filter((c): c is { type: "text"; text: string } => c.type === "text")
				.map((c) => c.text)
				.join("\n");

			if (!summary.trim()) {
				if (!signal.aborted) ctx.ui.notify("Compaction summary was empty, using default compaction", "warning");
				return;
			}

			return {
				compaction: {
					summary,
					firstKeptEntryId,
					tokensBefore,
					usage: response.usage,
				},
			};
		} catch (error) {
			const message = error instanceof Error ? error.message : String(error);
			ctx.ui.notify(`Compaction with ${AUX_MODEL} failed: ${message}, using default`, "error");
			return;
		}
	});
}
