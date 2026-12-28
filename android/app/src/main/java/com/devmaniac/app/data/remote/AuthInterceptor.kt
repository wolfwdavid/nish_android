package com.devmaniac.app.data.remote

import com.devmaniac.app.auth.AuthManager
import com.devmaniac.app.auth.AuthState
import kotlinx.coroutines.runBlocking
import okhttp3.Interceptor
import okhttp3.Response

/**
 * Attaches the caller's identity to every request.
 *
 * - Clerk session: `Authorization: Bearer <session JWT>` only. The backend
 *   takes the user id from the verified token, so the `clerk_user_id` query
 *   parameter the API methods add is dropped here.
 * - Dev user: `clerk-user-id` header plus the query parameter. Only accepted
 *   by a backend running with CLERK_DEV_TRUST_CLIENT_IDENTITY=true.
 *
 * runBlocking is safe here: Retrofit suspend calls run interceptors on
 * OkHttp dispatcher threads, and Clerk caches the session token so this is
 * almost always a cache hit.
 */
class AuthInterceptor(private val auth: AuthManager) : Interceptor {
    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request()
        val builder = request.newBuilder()
        when (val state = auth.state.value) {
            is AuthState.ClerkUser -> {
                val jwt = runBlocking { auth.bearerToken() }
                if (jwt != null) {
                    builder.header("Authorization", "Bearer $jwt")
                    builder.url(
                        request.url.newBuilder()
                            .removeAllQueryParameters("clerk_user_id")
                            .build()
                    )
                } else {
                    builder.header("clerk-user-id", state.clerkUserId)
                }
            }
            is AuthState.DevUser -> builder.header("clerk-user-id", state.clerkUserId)
            AuthState.SignedOut -> Unit
        }
        return chain.proceed(builder.build())
    }
}
