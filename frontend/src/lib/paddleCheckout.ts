export type PaddleEnv = "sandbox" | "production"

export type PaddleInitState = {
  token: string
  environment: PaddleEnv
}

export type PaddleInitStep =
  | { action: "init"; token: string; environment: PaddleEnv }
  | { action: "open" }
  | { action: "mismatch" }

/** Paddle.js accepts Initialize and Environment.set once per page load. */
export function paddleInitStep(
  current: PaddleInitState | null,
  next: PaddleInitState,
): PaddleInitStep {
  if (!current) {
    return { action: "init", token: next.token, environment: next.environment }
  }
  if (current.token === next.token && current.environment === next.environment) {
    return { action: "open" }
  }
  return { action: "mismatch" }
}
