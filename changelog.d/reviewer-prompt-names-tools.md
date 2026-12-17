## Machine review: tell the local reviewer which tools it has

- On the agent-loop path, the system message now ends with a short block naming the tools offered in that run (`get_record`, `search_guidance`, `reference_enthalpy`) and when to use each. `reference_enthalpy` is to be called once for each offered thermo record before an enthalpy of formation is judged; on `ok` the finding names the source label and the difference in kJ/mol and in units of u, and on `not_available` it says nothing about a reference. The block lists exactly the tools sent with the request, and the caller's messages are not changed.
- A server that rejects `tools` gets the original messages with no mention of tools. The single-shot providers (cloud, and the local provider's one-call path) send the system prompt unchanged.
- With `REFERENCE_ENTHALPY_TABLE_PATH` or `REFERENCE_ENTHALPY_TABLE_SOURCE` unset or blank, the reviewer is no longer offered `reference_enthalpy`. A table that is set but missing or unreadable still answers `not_available` on each call.
- The system prompt and its version are unchanged; the added words are pinned with the other agent-loop words. No migration and no API change.
