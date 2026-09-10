# Arquitetura do core

Esta é a extração pública do núcleo do Dodomeki. O dashboard e os ambientes
específicos de deploy ficam fora deste repositório; a arquitetura abaixo mostra
as interfaces que o core oferece e os adaptadores opcionais que ele suporta.

```text
SaaS cliente
    │ SDK / REST
    ▼
API FastAPI (control/data plane local)
    │ 202 + idempotência
    ▼
SQS ──► event-worker ──► S3 event lake
                         └► DynamoDB online features

S3 snapshots ──► ml-worker ──► model registry ──► inference router
                                                     ▲
DynamoDB features ──────────────────────────────────┘
```

## Limites de responsabilidade

- **API:** autenticação, autorização, contratos, rate limit, consulta e comandos.
- **Event worker:** validação operacional, deduplicação, persistência bruta e materialização.
- **ML worker:** labels, features offline, treino, avaliação e promoção.
- **Inference:** resolver tenant/modelo/features, pontuar, explicar e registrar prediction.
- **UI externa:** apenas consumo de API; nenhuma regra de ML deve viver no
  frontend.

## Estado atual da implementação

O ambiente local usa SQLite, processamento inline e a chave `dev_workspace_key` como bootstrap. Quando `DATABASE_URL` aponta para PostgreSQL e `EVENT_QUEUE_URL` está configurada, a API usa SQLAlchemy/PostgreSQL e publica mensagens no SQS. Com `EVENTS_BUCKET` e `FEATURES_TABLE_NAME`, o worker grava o evento bruto no S3, materializa a mesma versão de features no DynamoDB e a inferência tenta ler primeiro o snapshot online, mantendo fallback relacional. Em staging e produção, os runtimes não executam `create_all`; a Lambda privada de migration aplica o head Alembic antes do tráfego. Os ambientes `development` e `ci` mantêm a criação automática para iteração e testes isolados.

## Multi-tenancy

`workspace_id` é derivado da credencial no servidor e nunca aceito como autoridade do payload. Todo registro persistido contém o tenant. O ambiente local suporta API keys hashadas por workspace; no staging, o Cognito é validado pelo JWT authorizer do API Gateway e a Lambda resolve o usuário autenticado para consultar/criar workspaces e emitir a primeira API key.

## Contrato de prediction

Toda resposta deve incluir `prediction_id`, `workspace_id`, `user_id`, `score`, `risk`, `model_version`, `reasons` e timestamp. Isso sustenta auditoria, feedback loop, explicabilidade e suporte.
