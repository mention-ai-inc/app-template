const LOCAL_ADDRESS = "http://localhost:3000";

const ENVIRONMENT = process.env.VITE_FEATURE_ENVIRONMENT ?? "";

export const IS_LOCAL = ENVIRONMENT === "local";

export const BASE_URL = IS_LOCAL
  ? LOCAL_ADDRESS
  : (process.env.WALK_BASE_URL ?? LOCAL_ADDRESS);

export const API_BASE = IS_LOCAL
  ? LOCAL_ADDRESS
  : process.env.VITE_API_URL || `https://${ENVIRONMENT}api.acme.example.com`;
