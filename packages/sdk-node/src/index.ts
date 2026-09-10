export type EventProperties = Record<string, unknown>;

/** Local default; pass `baseUrl` explicitly for a deployed environment. */
export const DEFAULT_API_BASE_URL = "http://localhost:8000";

export interface PredictiveOptions {
  apiKey: string;
  baseUrl?: string;
  timeoutMs?: number;
  maxRetries?: number;
  fetch?: typeof globalThis.fetch;
}

export interface TrackEvent {
  eventId?: string;
  userId: string;
  event: string;
  timestamp?: string | Date;
  properties?: EventProperties;
}

export interface IdentifyInput {
  userId: string;
  traits?: EventProperties;
}

export interface PredictionReason {
  feature: string;
  impact: number;
  explanation: string;
}

export interface ChurnPrediction {
  prediction_id: string;
  workspace_id: string;
  user_id: string;
  prediction: "churn";
  score: number;
  risk: "low" | "medium" | "high";
  engine_state: "cold_start" | "baseline" | "training" | "production" | "data_insufficient";
  model_version: string;
  reasons: PredictionReason[];
  generated_at: string;
}

export interface ConversionPrediction {
  prediction_id: string;
  workspace_id: string;
  user_id: string;
  prediction: "conversion";
  score: number;
  intent: "low" | "medium" | "high";
  engine_state: "cold_start" | "baseline" | "training" | "production" | "data_insufficient";
  model_version: string;
  reasons: PredictionReason[];
  action?: string | null;
  generated_at: string;
}

export interface LTVPrediction {
  prediction_id: string;
  workspace_id: string;
  user_id: string;
  prediction: "ltv";
  predicted_ltv: number;
  currency: string;
  horizon_days: number;
  confidence: number;
  engine_state: "cold_start" | "baseline" | "training" | "production" | "data_insufficient";
  model_version: string;
  reasons: PredictionReason[];
  generated_at: string;
}

export interface NextBestAction {
  signal_id: string;
  workspace_id: string;
  user_id: string;
  action: string;
  priority: "low" | "medium" | "high";
  confidence: number;
  engine_state: "cold_start" | "baseline" | "training" | "production" | "data_insufficient";
  model_version: string;
  triggered_by: string[];
  rationale: string;
  generated_at: string;
}

export interface Anomaly {
  feature: string;
  value: number;
  expected: number;
  z_score: number;
  severity: "warning" | "critical";
  explanation: string;
}

export interface AnomalyResponse {
  signal_id: string;
  workspace_id: string;
  user_id: string;
  status: "normal" | "anomalous";
  anomalies: Anomaly[];
  model_version: string;
  generated_at: string;
}

export interface RankingCandidate {
  candidateId: string;
  quality?: number;
  relevance?: number;
  availability?: number;
  recency?: number;
  [key: string]: unknown;
}

export interface RankedCandidate {
  candidate_id: string;
  rank: number;
  score: number;
  reasons: PredictionReason[];
}

export interface RankingResponse {
  request_id: string;
  model_version: string;
  results: RankedCandidate[];
  generated_at: string;
}

export interface RankingInput {
  requestId?: string;
  context?: Record<string, unknown>;
  candidates: RankingCandidate[];
  limit?: number;
  explorationEpsilon?: number;
}

export type MatchProfile = Record<string, unknown>;

export interface MatchTrainingExample {
  profile: MatchProfile;
  candidate: MatchProfile;
  label: number;
}

export interface MatchTrainInput {
  modelName?: string;
  examples: MatchTrainingExample[];
}

export interface MatchTrainResponse {
  model_name: string;
  model_version: string;
  algorithm: string;
  status: "trained";
  training_examples: number;
  metrics: Record<string, number>;
  trained_at: string;
}

export interface MatchCandidate {
  candidateId: string;
  profile: MatchProfile;
}

export interface MatchInput {
  modelName?: string;
  requestId?: string;
  profile: MatchProfile;
  candidates: MatchCandidate[];
  limit?: number;
}

export interface MatchResult {
  candidate_id: string;
  rank: number;
  score: number;
  reasons: PredictionReason[];
}

export interface MatchResponse {
  request_id: string;
  model_name: string;
  model_version: string;
  mode: "baseline" | "trained";
  results: MatchResult[];
  generated_at: string;
}

export interface MatchFeedbackInput {
  requestId: string;
  candidateId: string;
  outcome: number;
  value?: unknown;
}

export interface OutcomeInput {
  userId: string;
  outcome: string;
  predictionId?: string;
  timestamp?: string | Date;
  value?: unknown;
}

export class PredictiveAPIError extends Error {
  constructor(public readonly status: number, message: string) {
    super(message);
    this.name = "PredictiveAPIError";
  }
}

export class Predictive {
  private readonly apiKey: string;
  private readonly baseUrl: string;
  private readonly timeoutMs: number;
  private readonly maxRetries: number;
  private readonly requestFetch: typeof globalThis.fetch;

  public readonly predict = {
    churn: (userId: string) => this.request<ChurnPrediction>(`/v1/predict/churn/${encodeURIComponent(userId)}`),
    conversion: (userId: string) => this.request<ConversionPrediction>(`/v1/predict/conversion/${encodeURIComponent(userId)}`),
    ltv: (userId: string) => this.request<LTVPrediction>(`/v1/predict/ltv/${encodeURIComponent(userId)}`),
    nextBestAction: (userId: string) => this.request<NextBestAction>(`/v1/next-best-action/${encodeURIComponent(userId)}`),
    anomalies: (userId: string) => this.request<AnomalyResponse>(`/v1/anomalies/${encodeURIComponent(userId)}`),
  };

  public readonly rank = (input: RankingInput) => this.request<RankingResponse>("/v1/rank", {
    method: "POST",
    body: {
      request_id: input.requestId,
      context: input.context ?? {},
      candidates: input.candidates.map((candidate) => ({
        ...candidate,
        candidate_id: candidate.candidateId,
      })),
      limit: input.limit ?? 50,
      exploration_epsilon: input.explorationEpsilon ?? 0,
    },
  });

  public readonly trainMatch = (input: MatchTrainInput) => this.request<MatchTrainResponse>("/v1/match/train", {
    method: "POST",
    body: {
      model_name: input.modelName ?? "default",
      examples: input.examples,
    },
  });

  public readonly match = (input: MatchInput) => this.request<MatchResponse>("/v1/match", {
    method: "POST",
    body: {
      model_name: input.modelName ?? "default",
      request_id: input.requestId,
      profile: input.profile,
      candidates: input.candidates.map((candidate) => ({
        candidate_id: candidate.candidateId,
        profile: candidate.profile,
      })),
      limit: input.limit ?? 50,
    },
  });

  public readonly matchFeedback = (input: MatchFeedbackInput) => this.request<{ feedback_id: string; status: string }>("/v1/match/feedback", {
    method: "POST",
    body: {
      request_id: input.requestId,
      candidate_id: input.candidateId,
      outcome: input.outcome,
      value: input.value,
    },
  });

  public readonly matchModels = () => this.request<Array<{
    model_name: string;
    model_version: string;
    algorithm: string;
    training_examples: number;
    metrics: Record<string, number>;
    trained_at: string;
  }>>("/v1/match/models");

  constructor(options: PredictiveOptions) {
    this.apiKey = options.apiKey;
    this.baseUrl = (options.baseUrl ?? DEFAULT_API_BASE_URL).replace(/\/$/, "");
    this.timeoutMs = options.timeoutMs ?? 10_000;
    this.maxRetries = Math.max(0, options.maxRetries ?? 3);
    this.requestFetch = options.fetch ?? globalThis.fetch.bind(globalThis);
  }

  async track(input: TrackEvent): Promise<{ event_id: string; status: string }> {
    return this.request("/v1/events", {
      method: "POST",
      idempotencyKey: input.eventId,
      body: {
        event_id: input.eventId,
        user_id: input.userId,
        event: input.event,
        timestamp: input.timestamp instanceof Date ? input.timestamp.toISOString() : input.timestamp,
        properties: input.properties ?? {},
      },
    });
  }

  async trackBatch(inputs: TrackEvent[]): Promise<{ status: string; items: Array<{ event_id: string; status: string }> }> {
    return this.request("/v1/events/batch", {
      method: "POST",
      body: {
        events: inputs.map((input) => ({
          event_id: input.eventId,
          user_id: input.userId,
          event: input.event,
          timestamp: input.timestamp instanceof Date ? input.timestamp.toISOString() : input.timestamp,
          properties: input.properties ?? {},
        })),
      },
    });
  }

  async identify(input: IdentifyInput): Promise<{ user_id: string; status: string }> {
    return this.request("/v1/identify", {
      method: "POST",
      body: { user_id: input.userId, traits: input.traits ?? {} },
    });
  }

  async outcome(input: OutcomeInput): Promise<{ outcome_id: string; status: string }> {
    return this.request("/v1/outcomes", {
      method: "POST",
      body: {
        user_id: input.userId,
        outcome: input.outcome,
        prediction_id: input.predictionId,
        timestamp: input.timestamp instanceof Date ? input.timestamp.toISOString() : input.timestamp,
        value: input.value,
      },
    });
  }

  private async request<T>(
    path: string,
    options: { method?: string; body?: unknown; idempotencyKey?: string } = {},
  ): Promise<T> {
    const headers: Record<string, string> = {
      "content-type": "application/json",
      "x-api-key": this.apiKey,
    };
    if (options.idempotencyKey) headers["idempotency-key"] = options.idempotencyKey;
    for (let attempt = 0; attempt <= this.maxRetries; attempt += 1) {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), this.timeoutMs);
      try {
        const response = await this.requestFetch(`${this.baseUrl}${path}`, {
          method: options.method ?? "GET",
          headers,
          body: options.body === undefined ? undefined : JSON.stringify(options.body),
          signal: controller.signal,
        });
        const payload = await response.json().catch(() => ({}));
        if (response.ok) return payload as T;
        if (!this.shouldRetry(response.status) || attempt === this.maxRetries) {
          throw new PredictiveAPIError(response.status, payload.detail ?? "Predictive API request failed");
        }
      } catch (error) {
        if (error instanceof PredictiveAPIError) throw error;
        if (attempt === this.maxRetries) throw error;
      } finally {
        clearTimeout(timeout);
      }
      await new Promise((resolve) => setTimeout(resolve, Math.min(1_000 * 2 ** attempt, 8_000)));
    }
    throw new Error("Predictive request exhausted retries");
  }

  private shouldRetry(status: number): boolean {
    return status === 408 || status === 425 || status === 429 || status >= 500;
  }
}

export default Predictive;
