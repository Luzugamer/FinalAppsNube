import axios from 'axios';
import { shouldEndSession } from '../utils/auth-session';

const api = axios.create({
  baseURL: import.meta.env.VITE_API_URL || 'http://localhost:8000/api',
});

api.interceptors.request.use((config) => {
  if (globalThis.crypto?.randomUUID) {
    config.headers['X-Request-ID'] = globalThis.crypto.randomUUID();
  }
  const token = localStorage.getItem('token');
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

api.interceptors.response.use(
  (response) => {
    response.requestId = response.headers['x-request-id'];
    return response;
  },
  (error) => {
    error.requestId = error.response?.headers?.['x-request-id'];
    if (shouldEndSession(error, localStorage.getItem('token'))) {
      localStorage.removeItem('token');
      localStorage.removeItem('user');
      window.location.href = '/login';
    }
    return Promise.reject(error);
  }
);

export default api;
