#!/usr/bin/env python3
"""Verifica se as credenciais de Meta Ads e Google Ads dos segredos do
repositório funcionam.

Roda no GitHub Actions (os segredos só existem lá). O repositório é público,
então os logs também são: o script só diz se cada credencial funciona, nunca
mostra tokens nem dados da conta (nomes, IDs, valores de campanha).

Saída: uma anotação por item (notice = ok, warning = atenção, error = falha),
um resumo em tabela na página da execução, e código de saída 1 se algo falhou.
"""

import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

TIMEOUT = 30
# A Meta recusa chamadas de anúncios sem versão ou em versão antiga.
GRAPH = "https://graph.facebook.com/" + (os.environ.get("META_API_VERSION") or "v26.0")
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_ADS = "https://googleads.googleapis.com"

# (plataforma, item, status, detalhe); status é "ok", "aviso" ou "erro"
results = []


def env(name):
    return os.environ.get(name, "").strip()


def report(platform, item, status, detail):
    results.append((platform, item, status, detail))
    level = {"ok": "notice", "aviso": "warning", "erro": "error"}[status]
    msg = f"{item}: {detail}"
    msg = msg.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::{level} title={platform}::{msg}", flush=True)


def http(method, url, *, params=None, form=None, json_body=None, headers=None):
    """Faz a requisição e devolve (status_http, corpo). Corpo vira dict se for JSON."""
    if params:
        url += "?" + urllib.parse.urlencode(params)
    headers = dict(headers or {})
    body = None
    if form is not None:
        body = urllib.parse.urlencode(form).encode()
    elif json_body is not None:
        body = json.dumps(json_body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except (urllib.error.URLError, TimeoutError) as e:
        return 0, f"falha de rede: {getattr(e, 'reason', e)}"
    text = raw.decode("utf-8", "replace")
    try:
        return status, json.loads(text)
    except ValueError:
        return status, text


def short(text, limit=200):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def fmt_date(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%d/%m/%Y")


# ---------------------------------------------------------------- Meta Ads

META_ACCOUNT_STATUS = {
    1: "ativa",
    2: "desativada",
    3: "com pagamento pendente",
    7: "em análise de risco",
    8: "aguardando acerto de pagamento",
    9: "em período de carência",
    100: "em encerramento",
    101: "encerrada",
}


def meta_error(status, body):
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        err = body["error"]
        return short(f"HTTP {status}, código {err.get('code')}: {err.get('message', '')}")
    return short(f"HTTP {status}: {body}")


def check_meta():
    p = "Meta Ads"
    token = env("META_ADS_TOKEN")
    if not token:
        report(p, "META_ADS_TOKEN", "erro", "segredo vazio ou ausente")
        return

    status, body = http("GET", f"{GRAPH}/me", params={"fields": "id", "access_token": token})
    if status == 0:
        report(p, "META_ADS_TOKEN", "erro", f"não foi possível falar com a Meta ({short(body)})")
        return
    if status != 200:
        report(p, "META_ADS_TOKEN", "erro", f"a Meta recusou o token ({meta_error(status, body)})")
        return
    report(p, "META_ADS_TOKEN", "ok", "token válido")

    # Validade e permissões do token
    scopes = None
    status, body = http(
        "GET", f"{GRAPH}/debug_token", params={"input_token": token, "access_token": token}
    )
    data = body.get("data") if status == 200 and isinstance(body, dict) else None
    if isinstance(data, dict):
        scopes = data.get("scopes")
        expiries = [t for t in (data.get("expires_at"), data.get("data_access_expires_at")) if t]
        if not expiries:
            report(p, "Validade do token", "ok", "não expira")
        else:
            first = min(expiries)
            days = (first - datetime.datetime.now(datetime.timezone.utc).timestamp()) / 86400
            when = f"expira em {fmt_date(first)} (daqui a {int(days)} dias)"
            if days < 15:
                report(p, "Validade do token", "aviso", when + "; gere um token de usuário do sistema, que não expira")
            else:
                report(p, "Validade do token", "ok", when)
    else:
        report(p, "Validade do token", "aviso", "não foi possível consultar a validade")

    if scopes is None:
        status, body = http("GET", f"{GRAPH}/me/permissions", params={"access_token": token})
        if status == 200 and isinstance(body, dict):
            scopes = [x["permission"] for x in body.get("data", []) if x.get("status") == "granted"]
    if scopes is not None:
        ads = [s for s in ("ads_read", "ads_management") if s in scopes]
        if ads:
            report(p, "Permissões", "ok", "tem " + " e ".join(ads))
        else:
            report(p, "Permissões", "erro", "o token não tem ads_read nem ads_management: não lê dados de anúncios")

    # Contas de anúncio que o token enxerga (só a contagem)
    status, body = http(
        "GET", f"{GRAPH}/me/adaccounts", params={"fields": "account_status", "limit": 200, "access_token": token}
    )
    if status == 200 and isinstance(body, dict):
        accounts = body.get("data", [])
        more = "mais de " if body.get("paging", {}).get("next") else ""
        active = sum(1 for a in accounts if a.get("account_status") == 1)
        if accounts:
            report(p, "Contas de anúncio", "ok", f"o token enxerga {more}{len(accounts)} conta(s), {active} ativa(s)")
        else:
            report(p, "Contas de anúncio", "erro", "o token não enxerga nenhuma conta de anúncio")
    else:
        report(p, "Contas de anúncio", "erro", f"não foi possível listar ({meta_error(status, body)})")

    # Conta específica da Pili, se o ID foi informado
    account = env("META_AD_ACCOUNT_ID").replace(" ", "")
    if not account:
        report(p, "META_AD_ACCOUNT_ID", "aviso", "não informado: o dashboard vai precisar do ID da conta (act_...)")
        return
    if not account.startswith("act_"):
        account = "act_" + account
    status, body = http("GET", f"{GRAPH}/{account}", params={"fields": "account_status", "access_token": token})
    if status == 200 and isinstance(body, dict):
        st = body.get("account_status")
        label = META_ACCOUNT_STATUS.get(st, f"status {st}")
        report(p, "META_AD_ACCOUNT_ID", "ok" if st == 1 else "aviso", f"conta acessível, {label}")
    else:
        report(p, "META_AD_ACCOUNT_ID", "erro", f"o token não acessa essa conta ({meta_error(status, body)})")


# -------------------------------------------------------------- Google Ads

GOOGLE_ADS_ERRORS = {
    "DEVELOPER_TOKEN_NOT_APPROVED": "o developer token só tem acesso de teste e não lê contas reais; "
    "peça o Basic Access no Centro de API da conta de administrador (MCC)",
    "DEVELOPER_TOKEN_INVALID": "developer token inválido",
    "DEVELOPER_TOKEN_PROHIBITED": "o developer token não pode ser usado com este client id",
    "USER_PERMISSION_DENIED": "o usuário que gerou o refresh token não tem acesso a essa conta "
    "(se o acesso vem de uma MCC, informe GOOGLE_ADS_LOGIN_CUSTOMER_ID)",
    "CUSTOMER_NOT_ENABLED": "a conta está desativada ou cancelada",
    "CUSTOMER_NOT_FOUND": "conta não encontrada: confira o ID",
    "OAUTH_TOKEN_INVALID": "o token OAuth foi recusado",
    "NOT_ADS_USER": "a conta Google do refresh token não tem acesso a nenhuma conta do Google Ads",
}


def google_ads_error(status, body):
    codes = []
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        reasons = {d.get("reason") for d in body["error"].get("details", []) if isinstance(d, dict)}
        if "SERVICE_DISABLED" in reasons:
            return "a Google Ads API não está ativada no projeto do Google Cloud (APIs e serviços → Biblioteca)"
        if "ACCESS_TOKEN_SCOPE_INSUFFICIENT" in reasons:
            return "o refresh token foi gerado sem o escopo https://www.googleapis.com/auth/adwords"
        for detail in body["error"].get("details", []):
            for err in detail.get("errors", []):
                codes.extend(str(v) for v in err.get("errorCode", {}).values())
        if not codes:
            return short(f"HTTP {status}: {body['error'].get('message', '')}")
    else:
        return short(f"HTTP {status}: {body}")
    known = [GOOGLE_ADS_ERRORS[c] for c in codes if c in GOOGLE_ADS_ERRORS]
    return "; ".join(known) if known else "códigos " + ", ".join(codes)


def find_ads_api(headers):
    """Acha a versão mais nova da Google Ads API ainda no ar (elas expiram todo ano)."""
    for version in range(30, 17, -1):
        status, body = http("GET", f"{GOOGLE_ADS}/v{version}/customers:listAccessibleCustomers", headers=headers)
        if status in (404, 501):
            continue
        if isinstance(body, dict) and body.get("error", {}).get("status") == "UNIMPLEMENTED":
            continue
        return version, status, body
    return None, 0, None


def check_google():
    p = "Google Ads"
    client_id = env("GOOGLE_ADS_CLIENT_ID")
    client_secret = env("GOOGLE_ADS_CLIENT_SECRET")
    dev_token = env("GOOGLE_ADS_DEVELOPER_TOKEN")
    refresh = env("GOOGLE_ADS_REFRESH_TOKEN")

    for name, value in (
        ("GOOGLE_ADS_CLIENT_ID", client_id),
        ("GOOGLE_ADS_CLIENT_SECRET", client_secret),
        ("GOOGLE_ADS_DEVELOPER_TOKEN", dev_token),
    ):
        if not value:
            report(p, name, "erro", "segredo vazio ou ausente")
    if not client_id or not client_secret:
        return

    # Sem refresh token, um token inventado ainda mostra se o par client id/secret
    # é válido: o Google confere o cliente antes do token e responde invalid_grant.
    status, body = http(
        "POST",
        GOOGLE_TOKEN_URL,
        form={
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh or "teste-de-verificacao",
        },
    )
    error = body.get("error") if isinstance(body, dict) else None
    detail = short(f"{error}: {body.get('error_description', '')}") if error else short(f"HTTP {status}: {body}")

    if status == 200 and isinstance(body, dict) and body.get("access_token"):
        access = body["access_token"]
        print(f"::add-mask::{access}", flush=True)
        report(p, "CLIENT_ID, CLIENT_SECRET e REFRESH_TOKEN", "ok", "login OAuth funcionando")
    elif error == "invalid_client":
        report(p, "GOOGLE_ADS_CLIENT_ID e CLIENT_SECRET", "erro", f"o Google não reconhece esse par ({detail})")
        return
    elif error == "invalid_grant":
        report(p, "GOOGLE_ADS_CLIENT_ID e CLIENT_SECRET", "ok", "par válido")
        if refresh:
            report(p, "GOOGLE_ADS_REFRESH_TOKEN", "erro", "token recusado: expirado, revogado ou gerado com outro client id")
        else:
            report(
                p,
                "GOOGLE_ADS_REFRESH_TOKEN",
                "erro",
                "falta este segredo: sem ele não há login na conta do Google Ads (gere com o fluxo OAuth usando este client id)",
            )
        if dev_token:
            report(p, "GOOGLE_ADS_DEVELOPER_TOKEN", "aviso", "preenchido, mas só dá para testar depois que houver refresh token")
        return
    elif error == "unauthorized_client":
        report(p, "GOOGLE_ADS_REFRESH_TOKEN", "erro", "o refresh token foi gerado com outro client id")
        return
    else:
        report(p, "Login OAuth", "erro", f"resposta inesperada do Google ({detail})")
        return

    if not dev_token:
        return

    headers = {"Authorization": f"Bearer {access}", "developer-token": dev_token}
    login_id = env("GOOGLE_ADS_LOGIN_CUSTOMER_ID").replace("-", "").replace(" ", "")
    if login_id:
        headers["login-customer-id"] = login_id

    version, status, body = find_ads_api(headers)
    if version is None:
        report(p, "Google Ads API", "erro", "nenhuma versão da API respondeu")
        return
    if status == 200 and isinstance(body, dict):
        count = len(body.get("resourceNames", []))
        report(p, "GOOGLE_ADS_DEVELOPER_TOKEN", "ok", f"aceito pela API v{version}")
        if count:
            report(p, "Contas acessíveis", "ok", f"o login enxerga {count} conta(s)")
        else:
            report(p, "Contas acessíveis", "erro", "o login não enxerga nenhuma conta do Google Ads")
    else:
        report(p, "GOOGLE_ADS_DEVELOPER_TOKEN", "erro", google_ads_error(status, body))
        return

    customer = env("GOOGLE_ADS_CUSTOMER_ID").replace("-", "").replace(" ", "")
    if not customer:
        report(p, "GOOGLE_ADS_CUSTOMER_ID", "aviso", "não informado: o dashboard vai precisar do ID da conta (xxx-xxx-xxxx)")
        return
    status, body = http(
        "POST",
        f"{GOOGLE_ADS}/v{version}/customers/{customer}/googleAds:search",
        json_body={"query": "SELECT customer.id, customer.manager FROM customer LIMIT 1"},
        headers=headers,
    )
    rows = body.get("results", []) if status == 200 and isinstance(body, dict) else []
    if rows and rows[0].get("customer", {}).get("manager"):
        report(
            p,
            "GOOGLE_ADS_CUSTOMER_ID",
            "aviso",
            "é o ID de uma conta de administrador (MCC), que não tem anúncios próprios; "
            "o ideal é pôr esse ID em GOOGLE_ADS_LOGIN_CUSTOMER_ID e o da conta de anúncios aqui",
        )
    elif status == 200:
        report(p, "GOOGLE_ADS_CUSTOMER_ID", "ok", "leitura de dados da conta funcionando")
    else:
        report(p, "GOOGLE_ADS_CUSTOMER_ID", "erro", google_ads_error(status, body))


# ------------------------------------------------------------------ resumo


def write_summary():
    icon = {"ok": "✅", "aviso": "⚠️", "erro": "❌"}
    lines = ["## Verificação de credenciais", "", "| Plataforma | Item | | Resultado |", "|---|---|---|---|"]
    for platform, item, status, detail in results:
        lines.append(f"| {platform} | {item} | {icon[status]} | {detail.replace('|', '/')} |")
    text = "\n".join(lines) + "\n"
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)


def main():
    check_meta()
    check_google()
    write_summary()
    return 1 if any(r[2] == "erro" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
