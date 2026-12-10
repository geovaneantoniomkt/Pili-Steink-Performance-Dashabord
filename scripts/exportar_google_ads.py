#!/usr/bin/env python3
"""Exporta dados do Google Ads para relatórios, sem expor nada nos logs.

Roda no GitHub Actions, onde estão os segredos. O repositório é público, então
os dados saem criptografados: o JSON é compactado e cifrado com AES-256 (chave
aleatória), e essa chave é cifrada com a chave pública RSA do repositório
(.github/relatorio_chave_publica.pem). Só quem tem a chave privada, que nunca
entra no repositório, consegue ler.

O resultado sai como anotações da execução (dados-chave, dados-N-de-M e
dados-sha256), para ser lido pela API de check runs e decifrado fora do GitHub.

Período: PERIODO_INICIO e PERIODO_FIM (AAAA-MM-DD). Sem eles, os dois últimos
meses completos (em dezembro: outubro e novembro).
"""

import base64
import datetime
import gzip
import hashlib
import json
import math
import os
import secrets
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from verificar_credenciais import GOOGLE_ADS, GOOGLE_TOKEN_URL, env, find_ads_api, google_ads_error, http  # noqa: E402

CHAVE_PUBLICA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".github", "relatorio_chave_publica.pem")
MAX_ANOTACOES = 8  # o GitHub guarda poucas anotações por etapa; 2 ficam para chave e hash


def periodo():
    inicio, fim = env("PERIODO_INICIO"), env("PERIODO_FIM")
    if inicio and fim:
        return inicio, fim
    hoje = datetime.date.today()
    fim_d = hoje.replace(day=1) - datetime.timedelta(days=1)
    ini_d = (fim_d.replace(day=1) - datetime.timedelta(days=1)).replace(day=1)
    return ini_d.isoformat(), fim_d.isoformat()


def falhar(msg):
    print(f"::error title=Exportação Google Ads::{msg}", flush=True)
    sys.exit(1)


def login():
    status, body = http(
        "POST",
        GOOGLE_TOKEN_URL,
        form={
            "client_id": env("GOOGLE_ADS_CLIENT_ID"),
            "client_secret": env("GOOGLE_ADS_CLIENT_SECRET"),
            "grant_type": "refresh_token",
            "refresh_token": env("GOOGLE_ADS_REFRESH_TOKEN"),
        },
    )
    if status != 200 or not isinstance(body, dict) or not body.get("access_token"):
        falhar(f"login OAuth falhou (HTTP {status})")
    token = body["access_token"]
    print(f"::add-mask::{token}", flush=True)
    headers = {"Authorization": f"Bearer {token}", "developer-token": env("GOOGLE_ADS_DEVELOPER_TOKEN")}
    login_id = env("GOOGLE_ADS_LOGIN_CUSTOMER_ID").replace("-", "").replace(" ", "")
    if login_id:
        headers["login-customer-id"] = login_id
    return headers


def buscar(versao, cliente, headers, query):
    """Executa uma consulta GAQL, seguindo a paginação. Devolve as linhas."""
    linhas, token = [], None
    while True:
        corpo = {"query": query}
        if token:
            corpo["pageToken"] = token
        status, body = http(
            "POST", f"{GOOGLE_ADS}/v{versao}/customers/{cliente}/googleAds:search", json_body=corpo, headers=headers
        )
        if status != 200 or not isinstance(body, dict):
            raise RuntimeError(google_ads_error(status, body))
        for linha in body.get("results", []):
            for parte in linha.values():
                if isinstance(parte, dict):
                    parte.pop("resourceName", None)
            linhas.append(linha)
        token = body.get("nextPageToken")
        if not token:
            return linhas


def top_por_mes(linhas, chave, n):
    """Mantém as n linhas com mais custo em cada mês (palavras-chave e termos)."""
    por_mes = {}
    for linha in linhas:
        por_mes.setdefault(linha.get("segments", {}).get("month"), []).append(linha)
    saida = []
    for mes, grupo in por_mes.items():
        grupo.sort(key=lambda l: int(l.get("metrics", {}).get(chave, 0) or 0), reverse=True)
        saida.extend(grupo[:n])
    return saida


def resolver_conta(versao, cliente, headers):
    """Se o ID for de uma conta de administrador (MCC), acha a conta de anúncios
    pelo nome (RELATORIO_CONTA: nome ou ID) e passa a consultar por meio da MCC."""
    try:
        info = buscar(versao, cliente, headers, "SELECT customer.manager FROM customer LIMIT 1")
    except RuntimeError as e:
        falhar(f"não foi possível ler a conta: {e}")
    if not info or not info[0].get("customer", {}).get("manager"):
        return cliente
    filtro = env("RELATORIO_CONTA").lower()
    if not filtro:
        falhar("GOOGLE_ADS_CUSTOMER_ID é uma conta de administrador (MCC): informe o nome da conta em RELATORIO_CONTA")
    try:
        filhas = buscar(
            versao,
            cliente,
            headers,
            "SELECT customer_client.id, customer_client.descriptive_name, customer_client.status "
            "FROM customer_client WHERE customer_client.manager = FALSE",
        )
    except RuntimeError as e:
        falhar(f"não foi possível listar as contas da MCC: {e}")
    filhas = [c.get("customerClient", {}) for c in filhas]
    alvo = filtro.replace("-", "").replace(" ", "")
    if alvo.isdigit():
        # Pelo ID da conta (xxx-xxx-xxxx)
        candidatas = [[c for c in filhas if str(c.get("id")) == alvo]]
    else:
        # Do mais preciso ao mais amplo: nome exato e ativa, nome exato,
        # nome parcial e ativa, nome parcial.
        nome = lambda c: c.get("descriptiveName", "").strip().lower()  # noqa: E731
        ativa = lambda c: c.get("status") == "ENABLED"  # noqa: E731
        candidatas = [
            [c for c in filhas if nome(c) == filtro and ativa(c)],
            [c for c in filhas if nome(c) == filtro],
            [c for c in filhas if filtro in nome(c) and ativa(c)],
            [c for c in filhas if filtro in nome(c)],
        ]
    achadas = next((grupo for grupo in candidatas if len(grupo) == 1), None)
    if achadas is None:
        contagem = max(len(g) for g in candidatas)
        falhar(f"{contagem} contas da MCC correspondem a RELATORIO_CONTA; é preciso exatamente 1 (use o ID da conta)")
    headers.setdefault("login-customer-id", cliente)
    return str(achadas[0]["id"])


def coletar():
    inicio, fim = periodo()
    cliente = env("GOOGLE_ADS_CUSTOMER_ID").replace("-", "").replace(" ", "")
    if not cliente:
        falhar("falta GOOGLE_ADS_CUSTOMER_ID")
    headers = login()
    versao, status, body = find_ads_api(headers)
    if versao is None or status != 200:
        falhar("a Google Ads API não respondeu")
    cliente = resolver_conta(versao, cliente, headers)

    datas = f"segments.date BETWEEN '{inicio}' AND '{fim}'"
    consultas = {
        "conta": "SELECT customer.descriptive_name, customer.currency_code, customer.time_zone FROM customer LIMIT 1",
        "campanhas_mensal": (
            "SELECT campaign.id, campaign.name, campaign.status, campaign.advertising_channel_type, "
            "campaign.bidding_strategy_type, segments.month, metrics.cost_micros, metrics.impressions, "
            "metrics.clicks, metrics.interactions, metrics.conversions, metrics.conversions_value, "
            f"metrics.all_conversions FROM campaign WHERE {datas}"
        ),
        "diario": (
            "SELECT segments.date, metrics.cost_micros, metrics.impressions, metrics.clicks, "
            f"metrics.conversions FROM customer WHERE {datas}"
        ),
        "conversoes_por_acao": (
            "SELECT campaign.name, segments.month, segments.conversion_action_name, "
            "segments.conversion_action_category, metrics.conversions, metrics.all_conversions "
            f"FROM campaign WHERE {datas}"
        ),
        "dispositivos_mensal": (
            "SELECT segments.month, segments.device, metrics.cost_micros, metrics.impressions, "
            f"metrics.clicks, metrics.conversions FROM customer WHERE {datas}"
        ),
        "parcela_impressoes": (
            "SELECT campaign.name, segments.month, metrics.search_impression_share, "
            "metrics.search_budget_lost_impression_share, metrics.search_rank_lost_impression_share "
            f"FROM campaign WHERE campaign.advertising_channel_type = 'SEARCH' AND {datas}"
        ),
        "palavras_chave": (
            "SELECT campaign.name, ad_group.name, ad_group_criterion.keyword.text, "
            "ad_group_criterion.keyword.match_type, segments.month, metrics.impressions, metrics.clicks, "
            f"metrics.cost_micros, metrics.conversions FROM keyword_view WHERE {datas}"
        ),
        "termos_pesquisa": (
            "SELECT campaign.name, search_term_view.search_term, segments.month, metrics.impressions, "
            f"metrics.clicks, metrics.cost_micros, metrics.conversions FROM search_term_view WHERE {datas}"
        ),
    }
    dados = {
        "gerado_em": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "api_versao": versao,
        "periodo": {"inicio": inicio, "fim": fim},
        "conta_id": cliente,
        "via_mcc": "login-customer-id" in headers,
        "consultas": {},
        "linhas_totais": {},
        "erros": {},
    }
    for nome, query in consultas.items():
        try:
            linhas = buscar(versao, cliente, headers, query)
        except RuntimeError as e:
            dados["erros"][nome] = str(e)
            print(f"::warning title=Exportação Google Ads::{nome}: {e}", flush=True)
            continue
        dados["linhas_totais"][nome] = len(linhas)
        if nome in ("palavras_chave", "termos_pesquisa"):
            linhas = top_por_mes(linhas, "costMicros", 40)
        dados["consultas"][nome] = linhas
    return dados


def cifrar(dados):
    if not os.path.exists(CHAVE_PUBLICA):
        falhar("chave pública .github/relatorio_chave_publica.pem não encontrada")
    bruto = gzip.compress(json.dumps(dados, ensure_ascii=False, separators=(",", ":")).encode(), 9, mtime=0)
    with tempfile.TemporaryDirectory() as tmp:
        os.chmod(tmp, 0o700)
        p = lambda nome: os.path.join(tmp, nome)  # noqa: E731
        with open(p("dados.gz"), "wb") as f:
            f.write(bruto)
        with open(p("chave.txt"), "w") as f:
            f.write(secrets.token_hex(32) + "\n")
        subprocess.run(
            ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-salt",
             "-pass", f"file:{p('chave.txt')}", "-in", p("dados.gz"), "-out", p("dados.enc")],
            check=True,
        )
        subprocess.run(
            ["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", CHAVE_PUBLICA,
             "-pkeyopt", "rsa_padding_mode:oaep", "-pkeyopt", "rsa_oaep_md:sha256",
             "-in", p("chave.txt"), "-out", p("chave.enc")],
            check=True,
        )
        with open(p("chave.enc"), "rb") as f:
            chave = base64.b64encode(f.read()).decode()
        with open(p("dados.enc"), "rb") as f:
            cifrado = f.read()
    return chave, cifrado


def publicar(chave, cifrado):
    texto = base64.b64encode(cifrado).decode()
    tamanho = max(4000, math.ceil(len(texto) / MAX_ANOTACOES))
    partes = [texto[i : i + tamanho] for i in range(0, len(texto), tamanho)]
    if len(partes) > MAX_ANOTACOES:
        falhar("dados grandes demais para as anotações")
    print(f"::notice title=dados-chave::{chave}", flush=True)
    print(f"::notice title=dados-sha256::{hashlib.sha256(cifrado).hexdigest()}", flush=True)
    for i, parte in enumerate(partes, 1):
        print(f"::notice title=dados-{i}-de-{len(partes)}::{parte}", flush=True)


def main():
    dados = coletar()
    chave, cifrado = cifrar(dados)
    publicar(chave, cifrado)
    resumo = ", ".join(f"{k}: {v} linhas" for k, v in dados["linhas_totais"].items())
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(
                "## Exportação do Google Ads\n\n"
                f"Período: {dados['periodo']['inicio']} a {dados['periodo']['fim']}. "
                f"Consultas: {resumo}. Erros: {len(dados['erros'])}.\n\n"
                "Os dados estão criptografados nas anotações desta execução.\n"
            )
    return 1 if dados["erros"] and not dados["consultas"] else 0


if __name__ == "__main__":
    sys.exit(main())
