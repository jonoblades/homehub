import { apiClient } from "./api-client.js";

export class SystemService {
  async getStatus(options = {}) {
    return apiClient.get("/api/system/status", options);
  }
}
