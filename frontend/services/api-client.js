export class ApiError extends Error {
  constructor(message, status = null, cause = null, details = null) {
    super(message, cause ? { cause } : undefined);
    this.name = "ApiError";
    this.status = status;
    this.details = details;
  }
}

class ApiClient {
  async get(url, options = {}) {
    return this.request("GET", url, undefined, options);
  }

  async post(url, body, options = {}) {
    return this.request("POST", url, body, options);
  }

  async patch(url, body, options = {}) {
    return this.request("PATCH", url, body, options);
  }

  async delete(url, options = {}) {
    return this.request("DELETE", url, undefined, options);
  }

  async request(method, url, body, options = {}) {
    const timeout = options.timeout ?? 10000;
    const controller = new AbortController();
    const externalSignal = options.signal;

    const abortFromExternal = () => controller.abort(externalSignal.reason);
    if (externalSignal) {
      if (externalSignal.aborted) {
        abortFromExternal();
      } else {
        externalSignal.addEventListener("abort", abortFromExternal, { once: true });
      }
    }

    const timeoutId = setTimeout(() => {
      controller.abort(new DOMException("Request timed out", "TimeoutError"));
    }, timeout);

    try {
      const headers = { Accept: "application/json" };
      if (body !== undefined) headers["Content-Type"] = "application/json";
      const response = await fetch(url, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: controller.signal,
      });

      let data;
      try {
        data = await response.json();
      } catch (error) {
        throw new ApiError("The server returned invalid JSON", response.status, error);
      }

      if (!response.ok) {
        const message = typeof data.error === "string"
          ? data.error
          : typeof data.detail === "string"
            ? data.detail
            : `Request failed (${response.status})`;
        throw new ApiError(
          message,
          response.status,
          null,
          data,
        );
      }
      return data;
    } catch (error) {
      if (controller.signal.aborted) {
        if (controller.signal.reason?.name === "TimeoutError") {
          throw new ApiError("The request timed out", null, controller.signal.reason);
        }
        throw new ApiError("The request was cancelled", null, error);
      }
      if (error instanceof ApiError) throw error;
      throw new ApiError("Unable to reach the server", null, error);
    } finally {
      clearTimeout(timeoutId);
      if (externalSignal) {
        externalSignal.removeEventListener("abort", abortFromExternal);
      }
    }
  }
}

export const apiClient = new ApiClient();
