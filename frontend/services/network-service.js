import { apiClient } from "./api-client.js";

export class NetworkService {
  async getInternetStatus(options = {}) {
    return apiClient.get("/api/network/status", options);
  }

  async listDevices(options = {}) {
    const data = await apiClient.get("/api/network/devices", options);
    return data.devices;
  }

  async createDevice(device) {
    return apiClient.post("/api/network/devices", device);
  }

  async updateDevice(id, changes) {
    return apiClient.patch(
      `/api/network/devices/${encodeURIComponent(id)}`,
      changes,
    );
  }

  async deleteDevice(id) {
    return apiClient.delete(`/api/network/devices/${encodeURIComponent(id)}`);
  }
}
