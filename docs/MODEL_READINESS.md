# Prontidão dos modelos

## Resumo

O Dodomeki já possui uma camada funcional para todos os módulos do produto,
mas eles não têm a mesma maturidade. O runtime diferencia modelos treinados,
baselines estatísticos e regras explicáveis; o dashboard exibe somente os
módulos habilitados no workspace.

## Estado atual

| Módulo | Runtime atual | Dataset necessário para começar | Dataset necessário para personalizar | Estado |
|---|---|---|---|---|
| Churn | baseline explicável + Logistic Regression/XGBoost opcional | eventos + outcomes de churn | sim, snapshots temporais com outcomes maduros | funcional; pipeline de treino validado |
| Conversão | baseline probabilístico explicável | eventos de intenção e conversão | sim, conversões rotuladas | funcional como baseline |
| LTV | baseline determinístico por receita e engajamento | receita, plano ou MRR + eventos | sim, histórico de receita e retenção | funcional como baseline |
| Anomalias | z-score relativo à coorte | snapshots de features de uma coorte | não precisa de label, mas precisa de volume e histórico | funcional como detector estatístico |
| Next Best Action | regras configuráveis | sinais de churn/conversão + ações | feedback de ação e outcome | funcional como recomendação |
| Ranking | score ponderado + exploração controlada | candidatos, contexto e feedback opcional | sim, feedback/relevância observada | funcional como baseline |
| Match | similaridade de atributos + Logistic Regression opcional | pares de perfis com label 0/1 | sim, pares positivos e negativos do domínio | funcional como baseline e treino por workspace |

## O que o dataset sintético prova

O dataset sintético reproduzível valida:

- contrato de features;
- split temporal;
- cobertura de labels;
- treinamento e serialização do modelo;
- métricas de avaliação;
- fallback quando o XGBoost não está disponível.

Ele não prova que o modelo generaliza para um aplicativo real. Antes de
promover um modelo específico de workspace, precisamos de eventos e outcomes
reais daquele workspace, com uma janela de previsão já amadurecida.

## Validação já executada

Dataset: `artifacts/churn/synthetic.csv` (gerado localmente e ignorado pelo Git)

- 10.000 usuários;
- 8.000 linhas de treino e 2.000 de teste;
- split temporal;
- 4.134 positivos e 5.866 negativos;
- ROC-AUC: `0.785059`;
- PR-AUC: `0.710053`;
- recall no top 10%: `0.205446`;
- Brier score: `0.183255`;
- erro esperado de calibração: `0.028005`.

Esses números são somente do dataset sintético e não devem ser apresentados
como resultado de produção.

## Gatilho para treinamento específico

Churn deve permanecer em cold start até que existam, por padrão, pelo menos
50 outcomes positivos e 50 negativos maduros. Até lá, o sistema usa o baseline
explicável e mostra o progresso no dashboard.

Os demais módulos começam com baselines controlados. O treinamento específico
deve ser ativado apenas quando houver dados suficientes para o respectivo
objetivo:

- conversão: conversões e não conversões dentro da janela configurada;
- LTV: receita observada e retenção ao longo do horizonte;
- anomalias: coortes suficientes em várias janelas;
- ações: ação registrada e outcome posterior;
- ranking: feedback de relevância e resultado do candidato.

## Regra de produto

“Modelo disponível” não significa “modelo personalizado e validado”. A API e o
dashboard devem sempre mostrar:

- versão do runtime;
- modo: `baseline`, `rules` ou `production`;
- dataset/feature version quando houver treino;
- estado de cold start ou prontidão;
- limitações da previsão.
