import { MeResponseSchema, type MeResponse } from "../types/auth"
import { sendJson } from "./accountsHttp"

/** Changes the signed-in user's password. The answer replaces the session cookie; every other session ends. */
export async function changePassword(currentPassword: string, newPassword: string): Promise<MeResponse> {
    return MeResponseSchema.parse(await sendJson("POST", "/api/v1/auth/password", {
        current_password: currentPassword,
        new_password: newPassword,
    }))
}
