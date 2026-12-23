/**
 * RFC 9728 Protected Resource Metadata for the TryOn MCP server: tells an MCP client that
 * https://tryon.global/mcp takes tokens from our Supabase Auth (OAuth 2.1 server). Served at
 * /.well-known/oauth-protected-resource/mcp (the RFC's path for a resource with a path) and at
 * the bare /.well-known/oauth-protected-resource for clients that try that first.
 */
import { protectedResourceHandler } from 'mcp-handler';
import { AUTH_ISSUER } from './auth';

/** The MCP server's public origin. Production: https://tryon.global. Set MCP_PUBLIC_ORIGIN
 *  only to run the server elsewhere (e.g. http://localhost:3050 for a local test): MCP
 *  clients refuse a server whose metadata names a different address than the one they use. */
export const MCP_PUBLIC_ORIGIN = (process.env.MCP_PUBLIC_ORIGIN || 'https://tryon.global').replace(/\/+$/, '');

export const resourceMetadata = protectedResourceHandler({
  authServerUrls: [AUTH_ISSUER],
  resourceUrl: `${MCP_PUBLIC_ORIGIN}/mcp`,
});

export function metadataOptions(): Response {
  return new Response(null, {
    status: 204,
    headers: { 'access-control-allow-origin': '*', 'access-control-allow-methods': 'GET, OPTIONS', 'access-control-allow-headers': '*' },
  });
}
