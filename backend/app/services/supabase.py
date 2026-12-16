"""
Supabase service for database and storage operations
"""
import traceback

from supabase import create_client, Client
from functools import lru_cache
from typing import Optional, Dict, Any, Tuple
from datetime import datetime, timezone

from app.config import get_settings


settings = get_settings()


def _canonical_shopify_domain(shop_domain: str) -> str:
    """Normalize Shopify admin hostname to slug.myshopify.com (lowercase)."""
    s = (shop_domain or "").strip().lower()
    if not s:
        return s
    if s.endswith(".myshopify.com"):
        return s
    if "." in s:
        return s
    return f"{s}.myshopify.com"


def _shopify_domain_lookup_keys(shop_domain: str) -> list[str]:
    """Possible brands.shopify_domain values for the same shop (short slug vs full host)."""
    s = (shop_domain or "").strip().lower()
    if not s:
        return []
    canonical = _canonical_shopify_domain(s)
    short = canonical[: -len(".myshopify.com")] if canonical.endswith(".myshopify.com") else ""
    ordered = [canonical, s, short] if short else [canonical, s]
    out: list[str] = []
    seen: set[str] = set()
    for k in ordered:
        if k and k not in seen:
            seen.add(k)
            out.append(k)
    return out


def _normalize_brand_shopify_domain_for_storage(shop_domain: str) -> str:
    """Store canonical myshopify host when the value is a bare slug or *.myshopify.com."""
    raw = (shop_domain or "").strip()
    if not raw:
        return raw
    sl = raw.lower()
    if sl.endswith(".myshopify.com") or "." not in sl:
        return _canonical_shopify_domain(raw)
    return raw


@lru_cache()
def get_supabase_client() -> Client:
    """Get cached Supabase client with service role key"""
    return create_client(
        settings.supabase_url,
        settings.supabase_service_key
    )


class SupabaseService:
    """Service for Supabase operations"""
    
    def __init__(self):
        self.client = get_supabase_client()
    
    # ==========================================
    # FIT PASSPORT OPERATIONS
    # ==========================================
    
    async def get_fit_passport(self, user_id: str) -> Optional[Dict[str, Any]]:
        """Get fit passport by user ID"""
        try:
            response = self.client.table("fit_passports").select("*").eq("user_id", user_id).single().execute()
            return response.data if response.data else None
        except Exception:
            # .single() throws PGRST116 when 0 rows found
            response = self.client.table("fit_passports").select("*").eq("user_id", user_id).execute()
            return response.data[0] if response.data else None
    
    async def ensure_fit_passport(
        self,
        user_id: str,
        height: int,
        weight: Optional[int],
        gender: str,
    ) -> bool:
        """Make sure the shopper has a fit passport holding what this avatar is being built
        from, marked as processing. Creates the row if the client never did (the widget
        onboards without visiting tryon.global), otherwise updates it in place. An avatar
        job with no passport row would run for minutes and then have nowhere to save.
        Returns False only if the row could not be written."""
        now = datetime.utcnow().isoformat()
        fields: Dict[str, Any] = {
            "height": int(height),
            "gender": gender,
            "status": "processing",
            "processing_started_at": now,
            "updated_at": now,
        }
        if weight is not None:
            fields["weight"] = int(weight)
        existing = self.client.table("fit_passports").select("id").eq("user_id", user_id).limit(1).execute()
        if existing.data:
            r = self.client.table("fit_passports").update(fields).eq("user_id", user_id).execute()
            return len(r.data or []) > 0
        try:
            r = self.client.table("fit_passports").insert({"user_id": user_id, **fields}).execute()
            return len(r.data or []) > 0
        except Exception as e:
            msg = str(e).lower()
            if "duplicate" in msg or "23505" in msg or "unique" in msg:
                # Raced with the client creating it: update what is now there.
                r = self.client.table("fit_passports").update(fields).eq("user_id", user_id).execute()
                return len(r.data or []) > 0
            raise

    async def update_fit_passport_status(
        self, 
        user_id: str, 
        status: str, 
        progress_message: str = ""
    ) -> bool:
        """Update processing status"""
        update_data = {
            "status": status,
            "updated_at": datetime.utcnow().isoformat()
        }
        
        if status == "processing":
            update_data["processing_started_at"] = datetime.utcnow().isoformat()
        elif status in ["completed", "failed"]:
            update_data["processing_completed_at"] = datetime.utcnow().isoformat()
        
        response = self.client.table("fit_passports").update(update_data).eq("user_id", user_id).execute()
        return len(response.data) > 0
    
    async def update_fit_passport_with_results(
        self,
        user_id: str,
        avatar_url: str,
        measurements: Dict[str, Any],  # Accept both int and float
        thumbnail_url: Optional[str] = None,
        pipeline_files: Optional[Dict[str, str]] = None
    ) -> bool:
        """Update fit passport with avatar and measurements
        
        CRITICAL: All measurements MUST be integers (database columns are INTEGER type)
        """
        def to_int(value):
            """Convert value to integer, return None if invalid"""
            if value is None:
                return None
            try:
                return int(round(float(value)))
            except (ValueError, TypeError):
                return None
        
        update_data = {
            "avatar_url": avatar_url,
            "avatar_thumbnail_url": thumbnail_url,
            "status": "completed",
            "processing_completed_at": datetime.utcnow().isoformat(),
            "updated_at": datetime.utcnow().isoformat(),
            # Measurements - convert all to integers
            "chest": to_int(measurements.get("chest")),
            "waist": to_int(measurements.get("waist")),
            "hips": to_int(measurements.get("hips")),
            "inseam": to_int(measurements.get("inseam")),
            "shoulder_width": to_int(measurements.get("shoulder_width")),
            "arm_length": to_int(measurements.get("arm_length")),
            "neck": to_int(measurements.get("neck")),
            "thigh": to_int(measurements.get("thigh")),
            "torso_length": to_int(measurements.get("torso_length")),
        }
        
        # Remove None values
        update_data = {k: v for k, v in update_data.items() if v is not None}
        
        if pipeline_files:
            update_data["pipeline_files"] = pipeline_files
        
        try:
            response = self.client.table("fit_passports").update(update_data).eq("user_id", user_id).execute()
            return len(response.data) > 0
        except Exception as e:
            if "pipeline_files" in str(e) and pipeline_files:
                print(f"[Supabase] pipeline_files column missing, retrying without it")
                update_data.pop("pipeline_files", None)
                response = self.client.table("fit_passports").update(update_data).eq("user_id", user_id).execute()
                return len(response.data) > 0
            raise
    
    async def update_measurements(
        self,
        user_id: str,
        measurements: Dict[str, Any]  # Accept both int and float
    ) -> bool:
        """Update only measurements (user-corrected)
        
        CRITICAL: All measurements MUST be integers (database columns are INTEGER type)
        """
        def to_int(value):
            """Convert value to integer, return None if invalid"""
            if value is None:
                return None
            try:
                return int(round(float(value)))
            except (ValueError, TypeError):
                return None
        
        update_data = {"updated_at": datetime.utcnow().isoformat()}
        
        # Convert all measurements to integers
        for key, value in measurements.items():
            int_value = to_int(value)
            if int_value is not None:
                update_data[key] = int_value
        
        response = self.client.table("fit_passports").update(update_data).eq("user_id", user_id).execute()
        return len(response.data) > 0
    
    # ==========================================
    # USER PHOTO OPERATIONS
    # ==========================================
    
    async def get_user_photo(self, user_id: str) -> Optional[Dict[str, Any]]:
        """Get latest user photo"""
        response = (
            self.client.table("user_photos")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        return response.data[0] if response.data else None
    
    # ==========================================
    # USER ADDRESSES (Shopper Passport)
    # ==========================================
    
    async def get_addresses(self, user_id: str) -> list:
        """List all addresses for a user, default first."""
        response = (
            self.client.table("user_addresses")
            .select("*")
            .eq("user_id", user_id)
            .order("is_default", desc=True)
            .order("created_at", desc=False)
            .execute()
        )
        return list(response.data) if response.data else []

    async def get_default_address(self, user_id: str) -> Optional[Dict[str, Any]]:
        """Get the default shipping address for a user, or the first address if none is default."""
        addresses = await self.get_addresses(user_id)
        if not addresses:
            return None
        default = next((a for a in addresses if a.get("is_default")), addresses[0])
        return default
    
    async def create_address(
        self,
        user_id: str,
        label: str,
        name: str,
        line1: str,
        city: str,
        postal_code: str,
        country: str,
        line2: Optional[str] = None,
        state: Optional[str] = None,
        is_default: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """Create address. If is_default=True, unsets other defaults for this user."""
        if is_default:
            self.client.table("user_addresses").update({"is_default": False}).eq("user_id", user_id).execute()
        row = {
            "user_id": user_id,
            "label": label,
            "name": name,
            "line1": line1,
            "line2": line2 or None,
            "city": city,
            "state": state or None,
            "postal_code": postal_code,
            "country": country,
            "is_default": is_default,
        }
        response = self.client.table("user_addresses").insert(row).execute()
        return response.data[0] if response.data else None
    
    async def update_address(
        self,
        address_id: str,
        user_id: str,
        label: Optional[str] = None,
        name: Optional[str] = None,
        line1: Optional[str] = None,
        line2: Optional[str] = None,
        city: Optional[str] = None,
        state: Optional[str] = None,
        postal_code: Optional[str] = None,
        country: Optional[str] = None,
        is_default: Optional[bool] = None,
    ) -> bool:
        """Update address. Verifies user_id owns the address. If is_default=True, unsets others."""
        # Verify ownership
        check = self.client.table("user_addresses").select("id").eq("id", address_id).eq("user_id", user_id).execute()
        if not check.data:
            return False
        update_data = {}
        if label is not None:
            update_data["label"] = label
        if name is not None:
            update_data["name"] = name
        if line1 is not None:
            update_data["line1"] = line1
        if line2 is not None:
            update_data["line2"] = line2
        if city is not None:
            update_data["city"] = city
        if state is not None:
            update_data["state"] = state
        if postal_code is not None:
            update_data["postal_code"] = postal_code
        if country is not None:
            update_data["country"] = country
        if is_default is not None:
            update_data["is_default"] = is_default
            if is_default:
                self.client.table("user_addresses").update({"is_default": False}).eq("user_id", user_id).execute()
        if not update_data:
            return True
        response = self.client.table("user_addresses").update(update_data).eq("id", address_id).eq("user_id", user_id).execute()
        return len(response.data) > 0
    
    async def delete_address(self, address_id: str, user_id: str) -> bool:
        """Delete address. Verifies user_id owns the address."""
        response = self.client.table("user_addresses").delete().eq("id", address_id).eq("user_id", user_id).execute()
        return len(response.data) > 0
    
    # ==========================================
    # STORAGE OPERATIONS
    # ==========================================
    
    def get_photo_signed_url(self, photo_path: str, expires_in: int = 3600) -> str:
        """Get signed URL for private photo (photos bucket is NOT public)."""
        try:
            response = self.client.storage.from_(settings.photos_bucket).create_signed_url(
                photo_path, 
                expires_in
            )
            url = ""
            if isinstance(response, dict):
                url = response.get("signedURL") or response.get("signedUrl") or ""
            elif hasattr(response, "signedURL"):
                url = response.signedURL or ""
            elif hasattr(response, "signedUrl"):
                url = response.signedUrl or ""
            if not url:
                print(f"[Supabase] Signed URL response has no URL: {response}")
            return url
        except Exception as e:
            print(f"[Supabase] Error creating signed URL for {photo_path}: {e}")
            return ""
    
    def ensure_avatars_bucket(self) -> bool:
        """Create the avatars storage bucket if it doesn't exist."""
        try:
            self.client.storage.create_bucket(
                settings.avatars_bucket,
                options={"public": True}
            )
            print(f"[Supabase] Created bucket: {settings.avatars_bucket}")
            return True
        except Exception as e:
            msg = str(e).lower()
            if "already exists" in msg or "duplicate" in msg or "409" in msg:
                return True
            print(f"[Supabase] ensure_avatars_bucket error: {e}")
            return False
    
    async def upload_avatar(self, user_id: str, file_data: bytes, filename: str) -> str:
        """
        Upload avatar file to storage (upsert — overwrites if already exists).
        
        Storage path: avatars/{user_id}/{filename}
        """
        file_path = f"{user_id}/{filename}"
        
        content_types = {
            ".glb": "model/gltf-binary",
            ".obj": "model/obj",
            ".png": "image/png",
            ".json": "application/json",
        }
        ext = "." + filename.rsplit(".", 1)[-1] if "." in filename else ""
        content_type = content_types.get(ext, "application/octet-stream")
        
        bucket = self.client.storage.from_(settings.avatars_bucket)
        
        # Strategy: try upload with upsert header, fall back to remove+upload, fall back to update
        try:
            bucket.upload(
                file_path, file_data,
                {"content-type": content_type, "x-upsert": "true"}
            )
        except Exception as first_err:
            print(f"[Supabase] Upload attempt 1 failed for {file_path}: {first_err}")
            try:
                bucket.remove([file_path])
                bucket.upload(file_path, file_data, {"content-type": content_type})
            except Exception as second_err:
                print(f"[Supabase] Upload attempt 2 (remove+upload) failed: {second_err}")
                try:
                    bucket.update(file_path, file_data, {"content-type": content_type})
                except Exception as third_err:
                    print(f"[Supabase] Upload attempt 3 (update) failed: {third_err}")
                    raise
        
        return bucket.get_public_url(file_path)
    
    async def upload_pipeline_files(
        self, 
        user_id: str, 
        files_bytes: dict,
        file_key_to_filename: dict = None
    ) -> dict:
        """
        Upload all pipeline output files to Supabase storage.
        Returns: Dict of {file_key: public_url}
        """
        self.ensure_avatars_bucket()
        
        if file_key_to_filename is None:
            file_key_to_filename = {
                "avatar_glb": "avatar_textured.glb",
                "avatar_glb_alt": "avatar_textured.glb",
                "skin_texture": "skin_texture.png",
                "original_mesh": "body_original.obj",
                "smpl_params": "smpl_params.npz",
                "tpose_mesh": "body_tpose.obj",
                "apose_mesh": "body_apose.obj",
                "measurements": "measurements.json",
                "face_crop": "face_crop.png",
                "avatar_texture": "avatar_texture.png",
                "skin_detection_mask": "skin_detection_mask.png",
            }
        
        SKIP_KEYS = {"skin_detection_mask"}
        
        uploaded_urls = {}
        
        for file_key, file_data in files_bytes.items():
            if file_key in SKIP_KEYS:
                print(f"[Supabase] Skipping {file_key} ({len(file_data)/1024:.0f} KB, debug-only)")
                continue
            if file_key == "avatar_glb_alt" and "avatar_glb" in files_bytes:
                continue
            filename = file_key_to_filename.get(file_key, f"{file_key}.bin")
            try:
                url = await self.upload_avatar(user_id, file_data, filename)
                uploaded_urls[file_key] = url
                print(f"[Supabase] Uploaded {file_key} -> {filename} ({len(file_data) / 1024:.1f} KB)")
            except Exception as e:
                print(f"[Supabase] FAILED to upload {file_key} -> {filename}: {e}")
                import traceback
                traceback.print_exc()
        
        return uploaded_urls

    def ensure_garments_bucket(self) -> bool:
        """
        Ensure the shared garments bucket exists (for structure garments/{brand_id}/{product_id}/...).
        Idempotent: safe to call on every brand signup. Creates bucket only if missing.
        """
        try:
            self.client.storage.create_bucket(
                settings.garments_bucket,
                options={"public": True}
            )
            print(f"[Supabase] Created bucket: {settings.garments_bucket}")
            return True
        except Exception as e:
            msg = str(e).lower()
            if "already exists" in msg or "duplicate" in msg or "409" in msg:
                return True
            print(f"[Supabase] ensure_garments_bucket: {e}")
            return False

    @staticmethod
    def garment_storage_path(brand_id: str, product_id: str, filename: str) -> str:
        """
        Path inside the garments bucket: brand_id/product_id/filename.
        Use for uploads and for storing in garments.sizes (relative path).
        """
        return f"{brand_id}/{product_id}/{filename}".replace("//", "/")

    def get_garment_public_url(self, brand_id: str, product_id: str, filename: str) -> str:
        """Public URL for a file in garments bucket at brand_id/product_id/filename."""
        path = self.garment_storage_path(brand_id, product_id, filename)
        return self.client.storage.from_(settings.garments_bucket).get_public_url(path)
    
    # ==========================================
    # ANALYTICS OPERATIONS (Category A schema)
    # ==========================================

    async def create_tryon_session(
        self,
        user_id: Optional[str] = None,
        shop_domain: Optional[str] = None,
        product_id: Optional[str] = None,
        product_name: Optional[str] = None,
        variant_id: Optional[str] = None,
        brand_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Create try-on session, return session_id for attribution"""
        import uuid
        session_token = str(uuid.uuid4())
        row = {
            "session_token": session_token,
            "user_id": user_id,
            "shop_domain": shop_domain,
            "product_id": product_id,
            "product_name": product_name,
            "variant_id": variant_id,
            "action": "opened",
        }
        response = self.client.table("tryon_sessions").insert(row).execute()
        if response.data and len(response.data) > 0:
            session_id = response.data[0]["id"]
            return {"session_id": str(session_id), "session_token": session_token}
        return None

    async def _get_preferred_fit(self, user_id: str) -> Optional[str]:
        """Fetch preferred_fit from fit_passports when user_id present. Used for enrichment."""
        try:
            r = self.client.table("fit_passports").select("preferred_fit").eq("user_id", user_id).single().execute()
            if r.data and r.data.get("preferred_fit"):
                return str(r.data["preferred_fit"])
        except Exception:
            pass
        return None

    async def _get_user_region(self, user_id: str) -> Tuple[Optional[str], Optional[str]]:
        """Get country and city for a user: from users table, else from default user_addresses. Returns (country, city)."""
        try:
            r = self.client.table("users").select("country, city").eq("id", user_id).single().execute()
            if r.data:
                uc, ucity = r.data.get("country"), r.data.get("city")
                if uc or ucity:
                    return (uc, ucity)
        except Exception:
            pass
        try:
            addr = await self.get_default_address(user_id)
            if addr:
                return (addr.get("country"), addr.get("city"))
        except Exception:
            pass
        return (None, None)

    def _resolve_brand_id(self, shop_domain: str) -> Optional[str]:
        """Resolve brand_id from brands.shopify_domain. Returns brand id (str) or None."""
        if not shop_domain or not shop_domain.strip():
            return None
        try:
            for key in _shopify_domain_lookup_keys(shop_domain):
                r = self.client.table("brands").select("id").eq("shopify_domain", key).limit(1).execute()
                if r.data and len(r.data) > 0:
                    return str(r.data[0]["id"])
        except Exception:
            pass
        return None

    def upsert_brand_for_shop(self, shop_domain: str, shopify_access_token: str) -> Optional[str]:
        """Create or update brand by shopify_domain; set shopify_access_token. Returns brand id or None."""
        if not shop_domain or not shop_domain.strip() or not shopify_access_token:
            return None
        shop = _canonical_shopify_domain(shop_domain)
        if not shop:
            return None
        try:
            brand_id = None
            existing_domain: Optional[str] = None
            for key in _shopify_domain_lookup_keys(shop_domain):
                r = self.client.table("brands").select("id", "shopify_domain").eq("shopify_domain", key).limit(1).execute()
                if r.data and len(r.data) > 0:
                    brand_id = str(r.data[0]["id"])
                    existing_domain = (r.data[0].get("shopify_domain") or "").strip()
                    break
            if brand_id:
                upd: Dict[str, Any] = {
                    "shopify_access_token": shopify_access_token,
                    "updated_at": datetime.utcnow().isoformat(),
                }
                if existing_domain and existing_domain.lower() != shop:
                    upd["shopify_domain"] = shop
                self.client.table("brands").update(upd).eq("id", brand_id).execute()
                return brand_id
            # Ensure garments bucket exists (garments/{brand_id}/{product_id}/...)
            self.ensure_garments_bucket()
            # Insert new brand (name/email required by schema)
            ins = self.client.table("brands").insert({
                "name": shop,
                "email": f"{shop.replace('.', '-')}@tryon-placeholder.local",
                "shopify_domain": shop,
                "shopify_access_token": shopify_access_token,
                "status": "active",
            }).execute()
            if ins.data and len(ins.data) > 0:
                new_brand_id = str(ins.data[0]["id"])
                self._create_brand_folder(new_brand_id)
                return new_brand_id
            print(f"[Supabase] upsert_brand_for_shop: insert OK but no row returned shop={shop!r}")
        except Exception as e:
            print(
                f"[Supabase] upsert_brand_for_shop error shop={shop_domain.strip()!r}: {e}\n{traceback.format_exc()}"
            )
        return None

    def get_brand_by_user_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        """Return the brand record owned by this user, or None."""
        if not user_id:
            return None
        try:
            r = self.client.table("brands").select("*").eq("user_id", user_id).limit(1).execute()
            if r.data and len(r.data) > 0:
                return r.data[0]
        except Exception as e:
            print(f"[Supabase] get_brand_by_user_id error: {e}")
        return None

    def get_brand_by_shopify_domain(self, shopify_domain: str) -> Optional[Dict[str, Any]]:
        """Return the brand record matching this shopify_domain, or None."""
        if not shopify_domain or not shopify_domain.strip():
            return None
        try:
            for key in _shopify_domain_lookup_keys(shopify_domain):
                r = self.client.table("brands").select("*").eq("shopify_domain", key).limit(1).execute()
                if r.data and len(r.data) > 0:
                    return r.data[0]
        except Exception as e:
            print(f"[Supabase] get_brand_by_shopify_domain error: {e}")
        return None

    def link_user_to_brand(self, brand_id: str, user_id: str, name: str, email: str) -> Optional[str]:
        """Update an existing brand (created by OAuth) with the user_id, real name, and email."""
        try:
            self.client.table("brands").update({
                "user_id": user_id,
                "name": name,
                "email": email,
                "updated_at": datetime.utcnow().isoformat(),
            }).eq("id", brand_id).execute()
            self.ensure_garments_bucket()
            self._create_brand_folder(brand_id)
            print(f"[Supabase] Linked user {user_id} to brand {brand_id}")
            return brand_id
        except Exception as e:
            print(f"[Supabase] link_user_to_brand error: {e}")
            return None

    def _create_brand_folder(self, brand_id: str) -> bool:
        """Create a folder for this brand inside the garments bucket by uploading a placeholder."""
        try:
            bucket = self.client.storage.from_(settings.garments_bucket)
            placeholder_path = f"{brand_id}/.folder"
            bucket.upload(
                placeholder_path,
                b"",
                {"content-type": "application/octet-stream", "x-upsert": "true"},
            )
            print(f"[Supabase] Created garments folder: {settings.garments_bucket}/{brand_id}/")
            return True
        except Exception as e:
            msg = str(e).lower()
            if "already exists" in msg or "duplicate" in msg:
                return True
            print(f"[Supabase] _create_brand_folder error: {e}")
            return False

    def create_brand_for_user(
        self,
        user_id: str,
        name: str,
        email: str,
        shopify_domain: Optional[str] = None,
    ) -> Optional[str]:
        """Create a brand record linked to a user. Returns brand_id or None."""
        self.ensure_garments_bucket()
        row: Dict[str, Any] = {
            "user_id": user_id,
            "name": name,
            "email": email,
            "status": "active",
        }
        if shopify_domain and shopify_domain.strip():
            row["shopify_domain"] = _normalize_brand_shopify_domain_for_storage(shopify_domain)
        try:
            ins = self.client.table("brands").insert(row).execute()
            if ins.data and len(ins.data) > 0:
                brand_id = str(ins.data[0]["id"])
                self._create_brand_folder(brand_id)
                return brand_id
        except Exception as e:
            print(f"[Supabase] create_brand_for_user error: {e}")
        return None

    def clear_shopify_tokens_matching_shop_domain(self, shop_domain: str) -> None:
        """GDPR shop redact: clear token on any brands row whose shopify_domain matches this shop (slug or full host)."""
        keys = _shopify_domain_lookup_keys(shop_domain)
        if not keys:
            return
        try:
            self.client.table("brands").update({
                "shopify_access_token": None,
                "is_active": False,
            }).in_("shopify_domain", keys).execute()
        except Exception as e:
            print(f"[Supabase] clear_shopify_tokens_matching_shop_domain error: {e}")

    def has_shopify_session(self, shop_domain: str) -> bool:
        """Return True if we have a non-empty shopify_access_token for this shop."""
        if not shop_domain or not shop_domain.strip():
            return False
        try:
            for key in _shopify_domain_lookup_keys(shop_domain):
                r = (
                    self.client.table("brands")
                    .select("shopify_access_token")
                    .eq("shopify_domain", key)
                    .limit(1)
                    .execute()
                )
                if r.data and len(r.data) > 0 and r.data[0].get("shopify_access_token"):
                    return True
        except Exception:
            pass
        return False

    async def track_event(
        self,
        event_type: str,
        user_id: Optional[str] = None,
        session_id: Optional[str] = None,
        brand_id: Optional[str] = None,
        shop_domain: Optional[str] = None,
        product_id: Optional[str] = None,
        variant_id: Optional[str] = None,
        country: Optional[str] = None,
        city: Optional[str] = None,
        preferred_fit: Optional[str] = None,
        event_data: Optional[Dict[str, Any]] = None,
        user_agent: Optional[str] = None,
        ip_address: Optional[str] = None,
        visitor_id: Optional[str] = None,
        product_handle: Optional[str] = None,
    ) -> Optional[str]:
        """Track analytics event — aligned to analytics_events schema. Enriches preferred_fit, country/city (user profile), brand_id (shop_domain).
        visitor_id / product_handle are columns from migration 013; until it is applied the
        insert is retried without them, so events keep flowing during the rollout."""
        # Enrich preferred_fit from fit_passports when user_id present
        if user_id:
            db_preferred_fit = await self._get_preferred_fit(user_id)
            preferred_fit = db_preferred_fit if db_preferred_fit is not None else preferred_fit
        # Enrich country/city from user profile (users or default address) when user_id present and not already set
        if user_id and (country is None or city is None):
            region_country, region_city = await self._get_user_region(user_id)
            if country is None and region_country:
                country = region_country
            if city is None and region_city:
                city = region_city
        # Resolve brand_id from shop_domain when not already set
        if shop_domain and brand_id is None:
            resolved_brand_id = self._resolve_brand_id(shop_domain)
            if resolved_brand_id:
                brand_id = resolved_brand_id
        row = {
            "event_type": event_type,
            "user_id": user_id,
            "session_id": session_id,
            "brand_id": brand_id,
            "shop_domain": shop_domain,
            "product_id": product_id,
            "variant_id": variant_id,
            "country": country,
            "city": city,
            "preferred_fit": preferred_fit,
            "event_data": event_data or {},
            "user_agent": user_agent,
            "ip_address": ip_address,
            "visitor_id": visitor_id,
            "product_handle": product_handle,
        }
        # Drop None values so DB uses defaults
        row = {k: v for k, v in row.items() if v is not None}
        response = self._insert_with_column_fallback("analytics_events", row, ("visitor_id", "product_handle"))
        event_id = str(response.data[0]["id"]) if response.data else None

        # Update tryon_sessions row with lifecycle data
        if session_id and event_type in (
            "size_recommended", "size_selected", "size_viewed",
            "add_to_cart", "purchase",
        ):
            self._update_tryon_session(session_id, event_type, event_data)

        return event_id

    def _update_tryon_session(
        self,
        session_id: str,
        event_type: str,
        event_data: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Progressively populate tryon_sessions with size/action/purchase data."""
        ed = event_data or {}
        update: Dict[str, Any] = {}
        try:
            if event_type == "size_recommended":
                update["size_recommended"] = ed.get("size")
            elif event_type == "size_selected":
                update["size_selected"] = ed.get("size")
            elif event_type == "size_viewed":
                cur = self.client.table("tryon_sessions").select("sizes_viewed").eq("id", session_id).limit(1).execute()
                existing = []
                if cur.data and cur.data[0].get("sizes_viewed"):
                    existing = cur.data[0]["sizes_viewed"]
                    if isinstance(existing, str):
                        existing = [existing]
                new_size = ed.get("size")
                if new_size and new_size not in existing:
                    existing.append(new_size)
                update["sizes_viewed"] = existing
            elif event_type == "add_to_cart":
                # tryon_sessions_action_check allows only opened|viewed|tried_on|added_to_cart|purchased.
                update["action"] = "added_to_cart"
                if ed.get("size"):
                    update["size_selected"] = ed["size"]
            elif event_type == "purchase":
                update["action"] = "purchased"
                update["purchase_order_id"] = ed.get("order_id")
                update["purchase_amount"] = ed.get("amount")

            if update:
                self.client.table("tryon_sessions").update(update).eq("id", session_id).execute()
        except Exception as e:
            # The event row is already written; a failed session update must not fail the
            # track call, but it must not vanish either.
            print(f"[Supabase] tryon_sessions update ({event_type}) failed for {session_id}: {e}")

    def get_session_context(self, session_id: str) -> Optional[Dict[str, Any]]:
        """Who/what/where of a try-on session, for stamping onto the order and
        refund events Shopify sends later: user_id from tryon_sessions, plus
        product, variant, device and location from the session's own widget
        events (newest non-empty value wins). Returns None when no such session
        exists, so callers never write a dangling session_id."""
        try:
            s = self.client.table("tryon_sessions").select("user_id").eq("id", session_id).limit(1).execute()
        except Exception:
            return None  # malformed id (not a UUID) is as good as unknown
        if not s.data:
            return None
        ctx: Dict[str, Any] = {"user_id": s.data[0].get("user_id")}
        fields = ("product_id", "variant_id", "country", "city", "user_agent", "ip_address")
        try:
            r = self.client.table("analytics_events").select(",".join(fields)).eq(
                "session_id", session_id
            ).order("created_at", desc=True).limit(50).execute()
            for row in r.data or []:
                for f in fields:
                    if ctx.get(f) is None and row.get(f):
                        ctx[f] = row[f]
        except Exception as e:
            print(f"[track_purchase] session context lookup failed for {session_id}: {e}")
        return ctx

    def find_purchase_for_order(self, shop_domain: Optional[str], order_id: str) -> Optional[Dict[str, Any]]:
        """The purchase event for one Shopify order (unique per order_id)."""
        q = self.client.table("analytics_events").select(
            "session_id,user_id,product_id,variant_id,country,city,user_agent,ip_address"
        ).eq("event_type", "purchase").eq("event_data->>order_id", order_id)
        if shop_domain:
            q = q.eq("shop_domain", shop_domain)
        r = q.limit(1).execute()
        return r.data[0] if r.data else None

    def return_exists(self, shop_domain: Optional[str], refund_id: str) -> bool:
        """Shopify retries webhooks; a refund must be counted once."""
        q = self.client.table("analytics_events").select("id").eq(
            "event_type", "return"
        ).eq("event_data->>refund_id", refund_id)
        if shop_domain:
            q = q.eq("shop_domain", shop_domain)
        r = q.limit(1).execute()
        return bool(r.data)

    async def track_purchase(
        self,
        order_id: str,
        session_id: Optional[str] = None,
        shop_domain: Optional[str] = None,
        amount: float = 0,
        currency: str = "USD",
        event_data: Optional[Dict[str, Any]] = None,
        variant_id: Optional[str] = None,
        country: Optional[str] = None,
        city: Optional[str] = None,
        user_agent: Optional[str] = None,
        ip_address: Optional[str] = None,
    ) -> Optional[str]:
        """
        Insert purchase event. Idempotent by order_id.
        Enriches with brand_id (from shop_domain). An order that came through
        the widget takes user, product, device and location from its try-on
        session, so it lines up with the session's other events. A store order
        without a session keeps the order's own device and shipping country.
        Returns event_id or None if duplicate (already processed).
        """
        payload = event_data or {}
        payload["order_id"] = order_id
        payload["amount"] = amount
        payload["currency"] = currency

        brand_id = self._resolve_brand_id(shop_domain) if shop_domain else None

        user_id: Optional[str] = None
        product_id: Optional[str] = None
        if session_id:
            ctx = self.get_session_context(session_id)
            if ctx is None:
                # analytics_events.session_id references tryon_sessions; an unknown
                # id would fail the insert and Shopify would retry forever.
                payload["unmatched_tryon_session_id"] = session_id
                session_id = None
            else:
                user_id = str(ctx["user_id"]) if ctx.get("user_id") else None
                product_id = ctx.get("product_id")
                variant_id = variant_id or ctx.get("variant_id")
                country = ctx.get("country") or country
                city = ctx.get("city") or city
                user_agent = ctx.get("user_agent") or user_agent
                ip_address = ctx.get("ip_address") or ip_address

        row = {
            "event_type": "purchase",
            "user_id": user_id,
            "session_id": session_id,
            "brand_id": brand_id,
            "shop_domain": shop_domain,
            "product_id": product_id,
            "variant_id": variant_id,
            "country": country,
            "city": city,
            "user_agent": user_agent,
            "ip_address": ip_address,
            "event_data": payload,
        }
        row = {k: v for k, v in row.items() if v is not None}

        try:
            response = self.client.table("analytics_events").insert(row).execute()
            event_id = str(response.data[0]["id"]) if response.data else None
        except Exception as e:
            if "duplicate" in str(e).lower() or "unique" in str(e).lower():
                return None  # Idempotent: already processed
            raise

        # Populate saved_items (closet) from order line_items
        if user_id and event_id:
            self._save_purchased_items_to_closet(
                user_id=user_id,
                shop_domain=shop_domain,
                order_data=payload,
                brand_name=None,
            )

        return event_id

    def _save_purchased_items_to_closet(
        self,
        user_id: str,
        shop_domain: Optional[str],
        order_data: Dict[str, Any],
        brand_name: Optional[str] = None,
    ) -> None:
        """Insert purchased line items into saved_items with list_type='closet'.
        Promotes any matching wishlist item to closet via upsert."""
        line_items = order_data.get("items") or []
        currency = str(order_data.get("currency", "USD") or "USD")

        # Resolve brand name from shop_domain if not provided
        if not brand_name and shop_domain:
            try:
                brand = self.get_brand_by_shopify_domain(shop_domain)
                if brand:
                    brand_name = brand.get("name")
            except Exception:
                pass

        # Also try to get line items from the raw Shopify order (nested in event_data)
        raw_line_items = order_data.get("line_items") or []

        items_to_save: list[Dict[str, Any]] = []

        for li in raw_line_items:
            product_id = str(li.get("product_id") or "").strip()
            if not product_id:
                continue
            row = {
                "user_id": user_id,
                "list_type": "closet",
                "product_id": product_id,
                "shop_domain": shop_domain or "",
                "variant_id": str(li.get("variant_id") or "").strip() or None,
                "product_name": (li.get("title") or li.get("name") or "").strip() or None,
                "product_price": float(li.get("price", 0) or 0),
                "currency": currency,
                "brand_name": brand_name,
            }
            items_to_save.append(row)

        if not items_to_save:
            return

        for item in items_to_save:
            try:
                # Remove wishlist entry if it exists (promote to closet)
                self.client.table("saved_items").delete().eq(
                    "user_id", user_id
                ).eq(
                    "product_id", item["product_id"]
                ).eq(
                    "shop_domain", item["shop_domain"]
                ).eq(
                    "list_type", "wishlist"
                ).execute()

                self.client.table("saved_items").upsert(
                    item,
                    on_conflict="user_id,product_id,shop_domain,list_type",
                ).execute()
            except Exception as e:
                print(f"[Supabase] _save_purchased_items_to_closet error for product {item.get('product_id')}: {e}")


    # ==========================================
    # DATA PIPELINE (migration 013; contract docs/plans/2026-12-05_PIPELINE_CONTRACTS.md)
    # Every table here is service-role only. Reads return [] / None on error so a missing
    # table (migration not yet applied) never breaks the request that called them.
    # ==========================================

    @staticmethod
    def _is_missing_column_error(e: Exception) -> bool:
        msg = str(e)
        return "PGRST204" in msg or ("column" in msg.lower() and ("does not exist" in msg or "Could not find" in msg))

    def _insert_with_column_fallback(self, table: str, row: Dict[str, Any], new_columns: tuple):
        """Insert; when the 013 columns are not there yet, insert again without them."""
        try:
            return self.client.table(table).insert(row).execute()
        except Exception as e:
            stripped = {k: v for k, v in row.items() if k not in new_columns}
            if stripped != row and self._is_missing_column_error(e):
                print(f"[Supabase] {table}: 013 columns missing, inserted without {list(new_columns)}")
                return self.client.table(table).insert(stripped).execute()
            raise

    def insert_tryon_session_row(self, row: Dict[str, Any], new_columns: tuple = ()) -> Optional[Dict[str, Any]]:
        """Insert a tryon_sessions row built by the route (session_token included)."""
        response = self._insert_with_column_fallback("tryon_sessions", row, new_columns)
        if response.data:
            return {"session_id": str(response.data[0]["id"]), "session_token": row.get("session_token")}
        return None

    def get_tryon_session_brief(self, session_id: str) -> Optional[Dict[str, Any]]:
        """Shop, visitor, consent and minor flag of one session (None when unknown)."""
        for cols in ("id,shop_domain,visitor_id,consent_analytics,is_minor", "id,shop_domain"):
            try:
                r = self.client.table("tryon_sessions").select(cols).eq("id", session_id).limit(1).execute()
                return r.data[0] if r.data else None
            except Exception as e:
                if not self._is_missing_column_error(e):
                    return None
        return None

    def set_session_consent(self, session_id: str, analytics: bool, current: Optional[bool]) -> bool:
        """Compare-and-set on tryon_sessions.consent_analytics (review round 3, N1): only
        null -> true|false, and true -> false (an explicit refusal). Never false -> true. A
        refusal also clears the visitor link. True when this call changed the row."""
        if current is False or (current is True and analytics is True):
            return False
        if current is True and analytics is False:
            fields = {"consent_analytics": False, "visitor_id": None}
            q = self.client.table("tryon_sessions").update(fields).eq("id", session_id).eq("consent_analytics", True)
        else:
            fields = {"consent_analytics": analytics}
            if analytics is False:
                fields["visitor_id"] = None
            q = self.client.table("tryon_sessions").update(fields).eq("id", session_id).is_("consent_analytics", "null")
        r = q.eq("is_minor", False).execute()
        return bool(r.data)

    def attach_visitor_to_session(self, session_id: str, visitor_id: str) -> None:
        """A beacon tells us which visitor a session belongs to; fill it once, never overwrite."""
        try:
            self.client.table("tryon_sessions").update({"visitor_id": visitor_id}).eq(
                "id", session_id).is_("visitor_id", "null").execute()
        except Exception as e:
            print(f"[Supabase] attach_visitor_to_session failed: {e}")

    def store_beacon_seen_since(self, event_type: str, shop: str, visitor_id: str, since_iso: str) -> bool:
        r = (
            self.client.table("analytics_events").select("id")
            .eq("event_type", event_type).eq("shop_domain", shop)
            .eq("event_data->>visitor_id", visitor_id).gte("created_at", since_iso)
            .limit(1).execute()
        )
        return bool(r.data)

    def upsert_session_body_inputs(self, row: Dict[str, Any]) -> None:
        self.client.table("session_body_inputs").upsert(row, on_conflict="session_id").execute()

    def forget_session_data(self, session_id: str) -> None:
        """Under-18 answer: nothing about this session may stay linked (amendment 3)."""
        for table in ("session_body_inputs", "interaction_points"):
            try:
                self.client.table(table).delete().eq("session_id", session_id).execute()
            except Exception as e:
                print(f"[Supabase] forget_session_data {table}: {e}")
        try:
            # Persisted, so every replica, restart and later order sees it (review #9).
            self._update_with_column_fallback(
                "tryon_sessions", {"visitor_id": None, "consent_analytics": False, "is_minor": True},
                ("visitor_id", "consent_analytics", "is_minor"), lambda q: q.eq("id", session_id))
        except Exception as e:
            print(f"[Supabase] forget_session_data tryon_sessions: {e}")

    def insert_interaction_points(self, rows: list) -> None:
        if rows:
            self.client.table("interaction_points").insert(rows).execute()

    def last_consent(self, shop: str, visitor_id: str) -> Optional[Dict[str, Any]]:
        r = (
            self.client.table("consent_log").select("analytics,marketing,preferences,sale_of_data,region")
            .eq("shop_domain", shop).eq("visitor_id", visitor_id)
            .order("created_at", desc=True).limit(1).execute()
        )
        return r.data[0] if r.data else None

    def insert_consent(self, row: Dict[str, Any]) -> None:
        self.client.table("consent_log").insert(row).execute()

    def insert_checkout_link(self, row: Dict[str, Any]) -> None:
        """Insert-only: the first pixel report for a checkout token wins (review #2)."""
        self.client.table("checkout_links").insert(row).execute()

    def get_checkout_link(self, shop: str, checkout_token: Optional[str]) -> Optional[Dict[str, Any]]:
        """Joined ONLY on the paid order's own checkout_token, never on an order id the
        browser reported (review #2)."""
        if not checkout_token:
            return None
        try:
            r = self.client.table("checkout_links").select("*").eq("shop_domain", shop).eq(
                "checkout_token", checkout_token).limit(1).execute()
            return r.data[0] if r.data else None
        except Exception as e:
            print(f"[Supabase] get_checkout_link: {e}")
        return None

    def upsert_client_link(self, shop: str, client_id: str, visitor_id: str) -> None:
        """Shopify's client id seen with our visitor id (migration 016)."""
        now = datetime.now(timezone.utc).isoformat()
        self.client.table("shopify_client_links").upsert(
            {"shop_domain": shop, "client_id": client_id, "visitor_id": visitor_id, "last_seen_at": now},
            on_conflict="shop_domain,client_id,visitor_id").execute()

    def visitor_for_client(self, shop: str, client_id: Optional[str]) -> Optional[str]:
        """The widget visitor most recently seen with this Shopify client id, or None."""
        if not client_id:
            return None
        try:
            r = (self.client.table("shopify_client_links").select("visitor_id").eq("shop_domain", shop)
                 .eq("client_id", client_id).order("last_seen_at", desc=True).limit(1).execute())
            return r.data[0]["visitor_id"] if r.data else None
        except Exception as e:
            print(f"[Supabase] visitor_for_client: {e}")
        return None

    def consent_states(self, shop: str, visitor_ids: list, until_iso: str) -> Dict[str, Dict[str, Any]]:
        """Latest consent_log row per visitor at or before `until_iso`. Raises when the lookup
        fails: an empty answer would read as "nobody withdrew" (review 2026-12-08, R4-4)."""
        out: Dict[str, Dict[str, Any]] = {}
        if not visitor_ids:
            return out
        r = (self.client.table("consent_log").select("visitor_id,analytics,created_at")
             .eq("shop_domain", shop).in_("visitor_id", list(visitor_ids)).lte("created_at", until_iso)
             .order("created_at", desc=True).limit(500).execute())
        for row in r.data or []:
            out.setdefault(row["visitor_id"], row)
        return out

    _SESSION_COLUMNS = (
        "id,shop_domain,user_id,product_id,product_name,variant_id,size_recommended,created_at,"
        "visitor_id,product_handle,shopify_product_id,device_class,consent_analytics,is_minor"
    )
    _SESSION_COLUMNS_LEGACY = "id,shop_domain,user_id,product_id,product_name,variant_id,size_recommended,created_at"

    def _select_sessions(self, build):
        try:
            return build(self._SESSION_COLUMNS).execute().data or []
        except Exception as e:
            if self._is_missing_column_error(e):
                try:
                    return build(self._SESSION_COLUMNS_LEGACY).execute().data or []
                except Exception as e2:
                    print(f"[Supabase] sessions lookup failed: {e2}")
                    return []
            print(f"[Supabase] sessions lookup failed: {e}")
            return []

    def get_tryon_sessions(self, session_ids: list, shop: str) -> list:
        """Sessions by id, of this shop only (case-insensitive): a session id named in a cart
        is a claim, and another store's session must never be found (review #1)."""
        if not session_ids or not shop:
            return []
        return self._select_sessions(
            lambda cols: self.client.table("tryon_sessions").select(cols).in_("id", list(session_ids))
            .ilike("shop_domain", shop.strip().lower()))

    def get_visitor_sessions(self, shop: str, visitor_id: str, since_iso: str, until_iso: str) -> list:
        if not visitor_id:
            return []
        return self._select_sessions(
            lambda cols: self.client.table("tryon_sessions").select(cols).ilike("shop_domain", shop.strip().lower())
            .eq("visitor_id", visitor_id).gte("created_at", since_iso).lte("created_at", until_iso)
            .order("created_at", desc=True).limit(50)
        )

    def get_recommendation_events(self, session_ids: list, shop: str) -> list:
        """Recommendation events of these sessions, written for this shop only."""
        if not session_ids or not shop:
            return []
        try:
            r = (
                self.client.table("analytics_events").select("session_id,shop_domain,event_type,event_data,created_at")
                .in_("session_id", list(session_ids)).ilike("shop_domain", shop.strip().lower())
                .in_("event_type", ["size_recommended", "size_finder_estimate_shown", "size_finder_completed"])
                .order("created_at").limit(500).execute()
            )
            return r.data or []
        except Exception as e:
            print(f"[Supabase] recommendation events lookup failed: {e}")
            return []

    def get_product_lookup(self, shop: str, product_ids: list) -> list:
        if not product_ids:
            return []
        try:
            r = self.client.table("product_attributes").select("product_id,handle,sizes").eq(
                "shop_domain", shop).in_("product_id", list(product_ids)).execute()
            return r.data or []
        except Exception as e:
            print(f"[Supabase] product_attributes lookup failed: {e}")
            return []

    def upsert_order_lines(self, rows: list, chunk: int = 200) -> None:
        """Upsert in groups of rows with the same columns. A bulk upsert sends the union of
        the rows' keys and fills a row's missing ones with NULL: a line without refund
        columns next to a refunded one broke NOT NULL returned_qty (2026-12-08), and NULLs
        would wipe outcome columns a row deliberately leaves out."""
        groups: Dict[tuple, list] = {}
        for r in rows or []:
            groups.setdefault(tuple(sorted(r)), []).append(r)
        for group in groups.values():
            for i in range(0, len(group), chunk):
                self.client.table("order_lines").upsert(
                    group[i:i + chunk], on_conflict="shop_domain,order_id,line_id").execute()

    def get_order_lines(self, shop: str, order_id: Optional[str] = None, checkout_token: Optional[str] = None) -> list:
        q = self.client.table("order_lines").select("*").eq("shop_domain", shop)
        if order_id:
            q = q.eq("order_id", order_id)
        elif checkout_token:
            q = q.eq("checkout_token", checkout_token)
        else:
            return []
        return q.execute().data or []

    def update_order_line(self, shop: str, order_id: str, line_id: str, fields: Dict[str, Any]) -> None:
        self.client.table("order_lines").update(fields).eq("shop_domain", shop).eq(
            "order_id", order_id).eq("line_id", line_id).execute()

    def update_order_lines_by_return(self, shop: str, return_id: str, fields: Dict[str, Any]) -> int:
        r = self.client.table("order_lines").update(fields).eq("shop_domain", shop).eq("return_id", return_id).execute()
        return len(r.data or [])

    def list_return_events(self, shop: Optional[str], order_id: str) -> list:
        """Return events of one order. The shop is compared case-insensitively: return
        events keep the shop header exactly as Shopify sent it, order_lines lower-case it."""
        r = self.client.table("analytics_events").select("shop_domain,event_data,created_at").eq(
            "event_type", "return").eq("event_data->>order_id", order_id).limit(100).execute()
        want = (shop or "").strip().lower()
        return [e for e in r.data or [] if not want or (e.get("shop_domain") or "").strip().lower() == want]

    # --- compliance (amendment 8) ---

    _CUSTOMER_TABLES = ("session_body_inputs", "interaction_points", "consent_log", "checkout_links",
                        "shopify_client_links")

    def find_customer_order_lines(self, shop: str, customer_id: Optional[str], order_ids: list,
                                  email_hash: Optional[str]) -> list:
        rows: dict = {}
        qs = []
        if customer_id:
            qs.append(lambda: self.client.table("order_lines").select("*").eq("shop_domain", shop).eq("customer_id", customer_id))
        if order_ids:
            qs.append(lambda: self.client.table("order_lines").select("*").eq("shop_domain", shop).in_("order_id", list(order_ids)))
        if email_hash:
            qs.append(lambda: self.client.table("order_lines").select("*").eq("shop_domain", shop).eq("customer_email_hash", email_hash))
        for q in qs:
            for r in q().execute().data or []:
                rows[r.get("id") or (r.get("order_id"), r.get("line_id"))] = r
        return list(rows.values())

    def find_user_id_by_email(self, email: Optional[str]) -> Optional[str]:
        """Our own account for a customer email, matched case-insensitively and exactly (one
        row, or none). Read through the service client; the email is never stored."""
        e = (email or "").strip().lower()
        if not e or "@" not in e or "%" in e or "_" in e:
            # ilike would treat % and _ as wildcards; compare those exactly instead
            if not e or "@" not in e:
                return None
            try:
                r = self.client.table("users").select("id,email").eq("email", e).limit(2).execute()
                return str(r.data[0]["id"]) if len(r.data or []) == 1 else None
            except Exception as ex:
                print(f"[Supabase] find_user_id_by_email failed: {ex}")
                return None
        try:
            r = self.client.table("users").select("id,email").ilike("email", e).limit(2).execute()
            rows = [x for x in r.data or [] if str(x.get("email") or "").strip().lower() == e]
            return str(rows[0]["id"]) if len(rows) == 1 else None
        except Exception as ex:
            print(f"[Supabase] find_user_id_by_email failed: {ex}")
            return None

    def collect_customer_data(self, shop: str, customer_id: Optional[str], order_ids: list,
                              email_hash: Optional[str], user_id: Optional[str] = None) -> Dict[str, Any]:
        """Every row tied to a customer in this shop: their order lines (customer id, orders
        named, email hash), the sessions of their TryOn account in THIS shop (user_id from the
        email; another merchant's sessions are not this merchant's to export or erase), then
        everything keyed by those sessions and visitors. Customers without order lines are
        found through the account and the email hash."""
        lines = self.find_customer_order_lines(shop, customer_id, order_ids, email_hash)
        account_sessions = []
        if user_id:
            account_sessions = self.client.table("tryon_sessions").select("id,visitor_id").eq(
                "user_id", user_id).ilike("shop_domain", shop).execute().data or []
        sessions = sorted({str(r["session_id"]) for r in lines if r.get("session_id")}
                          | {str(x["id"]) for x in account_sessions})
        visitors = sorted({str(r["visitor_id"]) for r in lines if r.get("visitor_id")}
                          | {str(x["visitor_id"]) for x in account_sessions if x.get("visitor_id")})
        orders = sorted({str(r["order_id"]) for r in lines if r.get("order_id")} | {str(o) for o in order_ids or []})
        out: Dict[str, Any] = {"order_lines": lines, "session_ids": sessions, "visitor_ids": visitors, "order_ids": orders}
        def sel(table, col, values):
            if not values:
                return []
            return self.client.table(table).select("*").eq("shop_domain", shop).in_(col, values).execute().data or []
        out["session_body_inputs"] = (sel("session_body_inputs", "session_id", sessions)
                                      + sel("session_body_inputs", "visitor_id", visitors)
                                      + sel("session_body_inputs", "user_id", [user_id] if user_id else []))
        out["interaction_points"] = sel("interaction_points", "session_id", sessions) + sel("interaction_points", "visitor_id", visitors)
        out["consent_log"] = sel("consent_log", "visitor_id", visitors)
        out["shopify_client_links"] = sel("shopify_client_links", "visitor_id", visitors)
        out["checkout_links"] = sel("checkout_links", "visitor_id", visitors) + sel("checkout_links", "order_id", orders)
        keys = visitors + ([f"e:{email_hash}"] if email_hash else []) + ([f"u:{user_id}"] if user_id else [])
        out["shopper_brand_stats"] = sel("shopper_brand_stats", "shopper_key", keys)
        out["user_id"] = user_id
        # Older tables: the widget events and sessions of the same sessions / visitors, and
        # the purchase / return events of the same orders.
        out["tryon_sessions"] = sel("tryon_sessions", "id", sessions) + sel("tryon_sessions", "visitor_id", visitors)
        out["analytics_events"] = self._customer_events(shop, sessions, visitors, orders, user_id)
        return out

    def _customer_events(self, shop: str, sessions: list, visitors: list, orders: list,
                         user_id: Optional[str] = None) -> list:
        """analytics_events of a customer. Shop compared case-insensitively: events keep the
        shop header as Shopify sent it."""
        rows: dict = {}
        def add(q):
            for r in q.execute().data or []:
                rows[r.get("id")] = r
        if sessions:
            add(self.client.table("analytics_events").select("*").ilike("shop_domain", shop).in_("session_id", sessions))
        if visitors:
            add(self.client.table("analytics_events").select("*").ilike("shop_domain", shop).in_("visitor_id", visitors))
        if user_id:
            add(self.client.table("analytics_events").select("*").ilike("shop_domain", shop).eq("user_id", user_id))
        for oid in orders:
            add(self.client.table("analytics_events").select("*").ilike("shop_domain", shop)
                .in_("event_type", ["purchase", "return"]).eq("event_data->>order_id", oid))
        return list(rows.values())

    def redact_customer(self, shop: str, customer_id: Optional[str], order_ids: list,
                        email_hash: Optional[str], user_id: Optional[str] = None) -> Dict[str, int]:
        """quiz_profiles are NOT touched: an account's own saved profile is the account
        holder's data with TryOn as controller, not the merchant's (review #13)."""
        found = self.collect_customer_data(shop, customer_id, order_ids, email_hash, user_id)
        counts: Dict[str, int] = {}
        def delete(table, col, values):
            if not values:
                return
            r = self.client.table(table).delete().eq("shop_domain", shop).in_(col, values).execute()
            counts[table] = counts.get(table, 0) + len(r.data or [])
        sessions, visitors, orders = found["session_ids"], found["visitor_ids"], found["order_ids"]
        delete("session_body_inputs", "session_id", sessions)
        delete("session_body_inputs", "visitor_id", visitors)
        delete("interaction_points", "session_id", sessions)
        delete("interaction_points", "visitor_id", visitors)
        delete("consent_log", "visitor_id", visitors)
        delete("shopify_client_links", "visitor_id", visitors)
        delete("checkout_links", "visitor_id", visitors)
        delete("checkout_links", "order_id", orders)
        delete("shopper_brand_stats", "shopper_key", visitors + ([f"e:{email_hash}"] if email_hash else [])
               + ([f"u:{user_id}"] if user_id else []))
        if user_id:
            delete("session_body_inputs", "user_id", [user_id])
        ids = [r["id"] for r in found["order_lines"] if r.get("id") is not None]
        if ids:
            r = self.client.table("order_lines").delete().in_("id", ids).execute()
            counts["order_lines"] = len(r.data or [])
        events = [r["id"] for r in found.get("analytics_events") or [] if r.get("id") is not None]
        for i in range(0, len(events), 200):
            r = self.client.table("analytics_events").delete().in_("id", events[i:i + 200]).execute()
            counts["analytics_events"] = counts.get("analytics_events", 0) + len(r.data or [])
        sess = sorted({str(r["id"]) for r in found.get("tryon_sessions") or [] if r.get("id")})
        if sess:
            r = self.client.table("tryon_sessions").delete().in_("id", sess).execute()
            counts["tryon_sessions"] = len(r.data or [])
        return counts

    SHOP_TABLES = (
        "order_lines", "session_body_inputs", "interaction_points", "consent_log", "checkout_links",
        "shopify_client_links", "product_attributes", "shopper_brand_stats", "brand_actions", "brand_signals", "model_runs",
    )

    def redact_shop(self, shop: str) -> Dict[str, Any]:
        """shop/redact: every pipeline row of the shop, plus its widget events and sessions.
        action_outcomes go with brand_actions (ON DELETE CASCADE). One table failing does not
        stop the others. compliance_requests is deleted too; the caller writes the record of
        this redact afterwards."""
        counts: Dict[str, Any] = {}
        for table in ("analytics_events", "tryon_sessions"):
            try:
                r = self.client.table(table).delete().ilike("shop_domain", shop).execute()
                counts[table] = len(r.data or [])
            except Exception as e:
                counts[table] = f"error: {e}"[:200]
        for table in self.SHOP_TABLES:
            try:
                r = self.client.table(table).delete().eq("shop_domain", shop).execute()
                counts[table] = len(r.data or [])
            except Exception as e:
                counts[table] = f"error: {e}"[:200]
        # compliance_requests: the exports go; redact records (counts only, no personal data)
        # stay as proof, including the row this redact is being processed from.
        try:
            r = self.client.table("compliance_requests").delete().eq("shop_domain", shop).eq(
                "topic", "customers/data_request").execute()
            counts["compliance_requests"] = len(r.data or [])
        except Exception as e:
            counts["compliance_requests"] = f"error: {e}"[:200]
        failed = {k: v for k, v in counts.items() if isinstance(v, str)}
        if failed:
            # Surface it: the request is retried instead of reported done (review #14).
            raise RuntimeError(f"shop/redact incomplete: {failed}")
        return counts

    def _update_with_column_fallback(self, table: str, fields: Dict[str, Any], new_columns: tuple, where) -> None:
        try:
            where(self.client.table(table).update(fields)).execute()
        except Exception as e:
            stripped = {k: v for k, v in fields.items() if k not in new_columns}
            if stripped != fields and self._is_missing_column_error(e):
                if stripped:
                    where(self.client.table(table).update(stripped)).execute()
            else:
                raise

    def insert_compliance_request(self, row: Dict[str, Any]) -> Optional[int]:
        r = self.client.table("compliance_requests").insert(row).execute()
        return r.data[0]["id"] if r.data else None

    def find_compliance_duplicate(self, shop: str, topic: str, request_id: Optional[str],
                                  payload_hash: str, since_iso: str) -> Optional[int]:
        """An earlier record of the same webhook (Shopify redelivers): same request id, or,
        without one, the same payload hash in the last 24 h."""
        q = self.client.table("compliance_requests").select("id").eq("shop_domain", shop).eq("topic", topic)
        if request_id:
            q = q.eq("request_id", request_id)
        else:
            q = q.eq("payload_hash", payload_hash).gte("created_at", since_iso)
        r = q.limit(1).execute()
        return r.data[0]["id"] if r.data else None

    def claim_compliance_request(self, row_id, lease_until_iso: str, now_iso: str) -> bool:
        """Take the row for processing: pending/failed, or 'processing' whose lease ran out
        (a worker died). One conditional UPDATE each, so two workers cannot both win."""
        fields = {"status": "processing", "processing_until": lease_until_iso}
        r = self.client.table("compliance_requests").update(fields).eq("id", row_id).in_(
            "status", ["pending", "failed"]).execute()
        if r.data:
            return True
        r = self.client.table("compliance_requests").update(fields).eq("id", row_id).eq(
            "status", "processing").lt("processing_until", now_iso).execute()
        return bool(r.data)

    def compliance_counts(self) -> Dict[str, int]:
        out = {}
        for status in ("pending", "processing", "failed", "gave_up"):
            r = self.client.table("compliance_requests").select("id").eq("status", status).limit(1000).execute()
            out[status] = len(r.data or [])
        return out

    def claim_daily_job(self, job: str, now_iso: str, not_since_iso: str) -> bool:
        """Guard row in pipeline_job_runs so one replica runs a daily job once a day."""
        r = self.client.table("pipeline_job_runs").update({"last_run_at": now_iso}).eq("job", job).lt(
            "last_run_at", not_since_iso).execute()
        if r.data:
            return True
        exists = self.client.table("pipeline_job_runs").select("job").eq("job", job).limit(1).execute()
        if exists.data:
            return False
        try:
            self.client.table("pipeline_job_runs").insert({"job": job, "last_run_at": now_iso}).execute()
            return True
        except Exception as e:
            if "duplicate" in str(e).lower() or "unique" in str(e).lower():
                return False  # another replica inserted it first
            raise

    def purge_expired_pipeline_data(self) -> Any:
        return self.client.rpc("purge_expired_pipeline_data", {}).execute().data

    def get_compliance_request(self, row_id) -> Optional[Dict[str, Any]]:
        r = self.client.table("compliance_requests").select("*").eq("id", row_id).limit(1).execute()
        return r.data[0] if r.data else None

    def update_compliance_request(self, row_id, fields: Dict[str, Any]) -> None:
        self.client.table("compliance_requests").update(fields).eq("id", row_id).execute()

    def list_open_compliance_requests(self, limit: int = 50) -> list:
        """pending rows, failed rows whose back-off ran out (processing_until holds the next
        try), and 'processing' rows whose lease ran out. 'gave_up' rows are never listed, so
        they cannot crowd out new requests (review 2026-12-08, R4-7)."""
        now = datetime.utcnow().isoformat()
        r = (self.client.table("compliance_requests").select("*").eq("status", "pending")
             .order("created_at").limit(limit).execute())
        rows = r.data or []
        due = (self.client.table("compliance_requests").select("*").eq("status", "failed")
               .lt("processing_until", now).order("created_at").limit(limit).execute())
        rows += due.data or []
        # failed with no retry time (reset by hand, or left by older code): due now
        unset = (self.client.table("compliance_requests").select("*").eq("status", "failed")
                 .is_("processing_until", "null").order("created_at").limit(limit).execute())
        rows += unset.data or []
        stale = (self.client.table("compliance_requests").select("*").eq("status", "processing")
                 .lt("processing_until", now).limit(limit).execute())
        return rows + (stale.data or [])

    def take_compliance_exports(self, shop: str) -> list:
        """The shop's finished data_request exports not fetched yet; marks them fetched.
        The retention function clears an export once fetched or after 30 days."""
        r = (self.client.table("compliance_requests").select("id,request_id,customer_id,export,created_at,processed_at")
             .eq("shop_domain", shop).eq("topic", "customers/data_request").eq("status", "done")
             .is_("fetched_at", "null").order("created_at").execute())
        rows = r.data or []
        if rows:
            # delivered: the customer id is no longer needed here (#9)
            self.client.table("compliance_requests").update({"fetched_at": datetime.utcnow().isoformat(),
                                                             "customer_id": None}).in_(
                "id", [x["id"] for x in rows]).execute()
        return rows


# Singleton instance
supabase_service = SupabaseService()
