#!/usr/bin/env python3
"""Decifra os dados que o workflow "Exportar Google Ads" publicou nas anotações.

Uso:
  python3 scripts/decifrar_exportacao.py CHAVE_PRIVADA.pem ANOTACOES.txt SAIDA.json

ANOTACOES.txt tem uma anotação por linha, no formato "titulo|mensagem"
(por exemplo, a saída de:
  gh api repos/DONO/REPO/check-runs/ID/annotations --jq '.[] | "\\(.title)|\\(.message)"').
"""

import base64
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile


def main(privada, anotacoes, saida):
    titulos = {}
    with open(anotacoes, encoding="utf-8") as f:
        for linha in f:
            titulo, _, msg = linha.rstrip("\n").partition("|")
            titulos[titulo] = msg.strip()
    partes = sorted(
        ((int(m.group(1)), int(m.group(2)), v) for t, v in titulos.items() if (m := re.fullmatch(r"dados-(\d+)-de-(\d+)", t))),
    )
    if not partes or len(partes) != partes[0][1]:
        sys.exit("partes faltando nas anotações")
    cifrado = base64.b64decode("".join(v for _, _, v in partes))
    if hashlib.sha256(cifrado).hexdigest() != titulos.get("dados-sha256"):
        sys.exit("hash não confere: as anotações vieram incompletas")
    with tempfile.TemporaryDirectory() as tmp:
        p = lambda nome: os.path.join(tmp, nome)  # noqa: E731
        with open(p("chave.enc"), "wb") as f:
            f.write(base64.b64decode(titulos["dados-chave"]))
        with open(p("dados.enc"), "wb") as f:
            f.write(cifrado)
        subprocess.run(
            ["openssl", "pkeyutl", "-decrypt", "-inkey", privada, "-pkeyopt", "rsa_padding_mode:oaep",
             "-pkeyopt", "rsa_oaep_md:sha256", "-in", p("chave.enc"), "-out", p("chave.txt")],
            check=True,
        )
        subprocess.run(
            ["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter", "200000",
             "-pass", f"file:{p('chave.txt')}", "-in", p("dados.enc"), "-out", p("dados.gz")],
            check=True,
        )
        with open(p("dados.gz"), "rb") as f:
            dados = json.loads(gzip.decompress(f.read()))
    with open(saida, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=1)
    print(f"ok: {saida}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
