# Depositing in TCKDB

Deposits go over HTTP with an API key. They are permanent: a mistake is superseded or rejected later, never edited away.
So **show the user what will be sent and to which instance, and send it once they agree.**

1. **Pick the producer.** For output of a workflow tool with a TCKDB adapter, such as ARC, use the adapter. Otherwise
   build the payload with `tckdb-client`, following the guide for the record type:
   <https://tckdb.github.io/TCKDB/>. A calculation and the product that rests on it go in one deposit
   (`POST /uploads/computed-species`, `POST /uploads/computed-reaction`, `POST /uploads/networks/pdep`).
2. **Include the evidence.** Attach the output log of each source calculation. A product without them is stored in the
   reference tier and can never be approved. State the `thermodynamic_target` and enthalpy reference of a thermo record:
   it cannot be approved without them.
3. **State only what the files or the user say.** Leave an unknown field out and tell the user. Guessed provenance is worse than
   missing provenance.
4. **Send it** with an `Idempotency-Key` header, and reuse that key for a retry of the same payload.
5. **Report** the refs that came back and every warning, in plain words. Done when each warning is either fixed in a new
   deposit or accepted by the user.

A 422 names the field and the problem. When it says that the science disagrees (the geometry does not match the SMILES,
the reaction does not balance), take it to the user: changing the payload until it passes would store something false.

New records start as `not_reviewed`. A curator approves them, and never their own.
