"""The program banner every ``output_log`` artifact must carry, so a producer can check a file before sending it."""

from __future__ import annotations

#: How many leading bytes are inspected for a banner.
OUTPUT_LOG_SIGNATURE_WINDOW = 4096

#: Program -> bytes that must appear in the first :data:`OUTPUT_LOG_SIGNATURE_WINDOW` bytes of its output log.
OUTPUT_LOG_SIGNATURES: dict[str, bytes] = {
    "gaussian": b"Entering Gaussian System",
    "orca": b"O   R   C   A",
    "qchem": b"Q-Chem",
    "molpro": b"MOLPRO",
    "psi4": b"Psi4",
    "nwchem": b"Northwest Computational Chemistry Package",
    "turbomole": b"TURBOMOLE",
    "cfour": b"CFOUR",
    # xtb prints ``* xtb version 6.7.1 (...)`` under a boxed ``x T B`` banner.
    "xtb": b"xtb version",
    # PySCF prints its version in the banner ``dump_input`` writes at verbose 4 or above.
    "pyscf": b"PySCF version",
}


def output_log_program(content: bytes) -> str | None:
    """The program whose banner opens ``content``, or ``None``.

    The match is case-sensitive and the first entry of the table in order wins. ``None`` is what the server
    refuses as ``output_log_signature_unrecognized`` for ``kind=output_log``.
    """
    head = content[:OUTPUT_LOG_SIGNATURE_WINDOW]
    return next((name for name, signature in OUTPUT_LOG_SIGNATURES.items() if signature in head), None)
