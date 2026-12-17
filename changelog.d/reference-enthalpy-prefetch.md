## Machine review: look up reference enthalpies before the local reviewer answers

- With a reference enthalpy table configured, TCKDB now makes the `reference_enthalpy` lookups itself before the local reviewer's first turn, once for each species entry with offered thermo records (or for the species entry when none of its thermo is offered), instead of waiting for the model to call the tool. Models that never called it now see the comparison.
- The answers reach the reviewer as one user message after the context, with a short preamble saying how to cite them: the source label, the difference in kJ/mol and the difference in u. When no lookup returned a reference, the message is one fixed sentence saying none is available, with no reason code or source label.
- Each lookup goes through the same path as a model call (argument check, offered-pair check, size clipping) and is stored as a `tool_call` and a `tool_result` event named `reference_enthalpy`. Their detail carries `initiated_by: "tckdb"`, and they come before the first `model_turn`.
- At most 6 species entries are looked up this way. They are not counted in `LLM_PRECHECK_MAX_TOOL_CALLS`, and they run even when that is 0. The tool is offered to the reviewer only when more species entries were offered than that, and its instruction then says it is for the entries not already in TCKDB's message. Otherwise the reviewer is neither offered it nor told about it.
- A server that does not accept tools gets the same message in its single structured call, with no mention of tools, and nothing is looked up twice. Cloud and other single-shot providers are unchanged.
- The system prompt and its version are unchanged; the new reviewer-facing words are pinned with the other agent-loop words.
- No migration and no API change.
