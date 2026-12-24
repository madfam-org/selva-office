/** A refused request. `status` tells "not allowed" (403) from "went wrong". */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}
