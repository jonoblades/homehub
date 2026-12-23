import { apiClient } from "./api-client.js";

export class NewsService {
  getNews(options = {}) {
    return apiClient.get("/api/news", options);
  }
}
