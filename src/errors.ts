/** An expected failure with a stable code that REST and MCP clients can act on. */
export class AppError extends Error {
  constructor(
    public code: string,
    message: string,
    public status = 400,
    public details: Record<string, unknown> = {},
  ) {
    super(message);
  }
  toJSON() {
    return { error: { code: this.code, message: this.message, ...this.details } };
  }
}
