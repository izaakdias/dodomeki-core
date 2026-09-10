# Dataset de matching

## Unidade de observação

Cada linha representa uma decisão de matching observada:

```json
{
  "source_id": "user_123",
  "candidate_id": "item_456",
  "profile": {"city": "SP", "interests": ["ai", "music"]},
  "candidate": {"city": "SP", "interests": ["ai"]},
  "label": 1,
  "timestamp": "2026-08-20T12:00:00Z"
}
```

`label` deve representar o resultado observado, e não uma opinião criada pelo
próprio modelo:

- `1`: houve o resultado definido pelo produto, como clique, resposta,
  contratação ou conexão aceita;
- `0`: o candidato foi elegível e mostrado, mas o resultado não aconteceu.

Impressões não elegíveis e candidatos nunca exibidos não devem ser misturados
com negativos comuns; eles precisam de uma regra própria ou devem ser removidos.

## Split correto

O split deve ser feito por `source_id` ou por tempo. Nunca faça somente um
split aleatório por linha quando o mesmo perfil aparece em treino e teste: isso
vaza contexto e produz métricas otimistas. Em produção, o ideal é:

1. treino com uma janela histórica;
2. validação com uma janela posterior para escolher hiperparâmetros;
3. teste final com perfis e período que não participaram de nenhuma decisão.

## Cobertura que vale a pena coletar

- positivos e negativos na mesma superfície de decisão;
- negativos difíceis, que parecem bons mas não converteram;
- variação por cidade, segmento, faixa de preço e disponibilidade;
- exposição, posição no ranking e contexto da requisição;
- feedback tardio, quando o resultado demora para acontecer.

O dataset sintético em `artifacts/matching/synthetic.jsonl` cria 300 perfis,
1.800 pares balanceados, separa 80/20 por perfil e injeta 8% de ruído de label.
Ele valida o pipeline, o split e as métricas, mas não mede generalização para
um caso real.

## Métricas mínimas

- `ROC-AUC`: separação global entre positivos e negativos;
- `PR-AUC`: qualidade quando positivos são raros;
- `NDCG@K`: qualidade da ordem dos primeiros resultados;
- `precision@K` e taxa de cobertura: impacto no produto;
- métricas por coorte: para detectar regressões escondidas em segmentos.

O treino só deve ser promovido quando houver volume mínimo, labels maduros,
baseline comparável e uma decisão clara sobre o custo de falso positivo e falso
negativo. Perfis devem conter apenas atributos necessários; e-mail, telefone,
documentos e outros identificadores pessoais não fazem parte do contrato.

## Validação com MIND-small

O adapter em `scripts/prepare_mind_match_dataset.py` transforma o MIND-small em
pares compatíveis com a Match API:

- histórico de cliques vira `profile`;
- notícia candidata vira `candidate`;
- clique observado vira `label`;
- cada impressão vira um `request_id` para MRR e NDCG.

O download oficial da Microsoft é a fonte preferida, mas atualmente responde
com `PublicAccessNotPermitted` no Azure Blob. Para reproduzir localmente sem
expandir o CSV de vários gigabytes:

```bash
python scripts/download_mind_small.py --source reczoo
python scripts/prepare_mind_match_dataset.py --max-impressions 10000
```

Por padrão, o segundo comando grava somente o relatório agregado. Se precisar
inspecionar os pares localmente, passe um caminho explícito em `--output` e
mantenha esse arquivo fora de commits e distribuições públicas.

O mirror `reczoo/MIND_small_x1` é usado somente como artefato local de pesquisa;
o pacote não é versionado, o JSONL derivado não deve ser redistribuído e a
licença do código MIT deste projeto não concede licença sobre os dados MIND.
Antes de usar os dados fora de pesquisa, aceite e siga os Microsoft Research
License Terms. O relatório reproduzível fica em
`artifacts/matching/mind_small_evaluation.json`.

O resultado atual do baseline, com 10.000 impressões por split, foi:

```json
{
  "roc_auc": 0.611276,
  "pr_auc": 0.064191,
  "mrr": 0.321783,
  "ndcg_at_5": 0.303147,
  "ndcg_at_10": 0.364383
}
```

Isso valida o pipeline de ranking e a integração do adapter, não a qualidade
de matching em pessoas, vagas ou produtos. O MIND tem uma distribuição de
cliques muito esparsa e é um benchmark de notícias; a validação de produto
deve usar feedback do domínio-alvo.
