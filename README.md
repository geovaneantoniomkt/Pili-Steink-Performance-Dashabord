# Pili Steink · Dashboard de performance

Dashboard de performance de mídia paga (Meta Ads e Google Ads) da Pili Steink.

## Credenciais

As chaves de API ficam em **Settings → Secrets and variables → Actions**.
O workflow [Verificar credenciais](.github/workflows/verificar-credenciais.yml)
testa todas a cada push (ou manualmente, em *Actions → Verificar credenciais →
Run workflow*) e mostra o resultado em uma tabela na página da execução.

| Segredo | Para quê | Obrigatório |
|---|---|---|
| `META_ADS_TOKEN` | Token de acesso da Meta com `ads_read` | Sim |
| `META_AD_ACCOUNT_ID` | ID da conta de anúncio (`act_...`) | Sim, para o dashboard |
| `GOOGLE_ADS_CLIENT_ID` | Cliente OAuth do Google Cloud | Sim |
| `GOOGLE_ADS_CLIENT_SECRET` | Segredo do cliente OAuth | Sim |
| `GOOGLE_ADS_DEVELOPER_TOKEN` | Token de desenvolvedor (Centro de API da MCC) | Sim |
| `GOOGLE_ADS_REFRESH_TOKEN` | Login OAuth de quem tem acesso à conta | Sim |
| `GOOGLE_ADS_CUSTOMER_ID` | ID da conta do Google Ads (`xxx-xxx-xxxx`) | Sim, para o dashboard |
| `GOOGLE_ADS_LOGIN_CUSTOMER_ID` | ID da MCC, se o acesso vier por ela | Só com MCC |

Os IDs de conta também podem ficar como *variables* em vez de *secrets*.

O repositório é público, então os logs do Actions também são: o script de
verificação só informa se cada credencial funciona, sem mostrar tokens nem
dados das contas.
