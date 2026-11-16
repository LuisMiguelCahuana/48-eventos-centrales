"""Subidas autenticadas en Cloudinary; claves usadas solo en servidor."""
from io import BytesIO
import hashlib
import warnings
from PIL import Image
import cloudinary
import cloudinary.uploader
import cloudinary.utils

MAX_BYTES = 10 * 1024 * 1024


def validate_image(raw):
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError("Cada foto debe ocupar como máximo 10 MB.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(BytesIO(raw)) as im:
            if im.format not in ("JPEG", "PNG", "WEBP"):
                raise ValueError("Solo se admiten fotos JPEG, PNG o WEBP.")
            if im.width * im.height > 40000000:
                raise ValueError("La foto supera los 40 megapíxeles.")
            im.verify()
    return raw


def config(secrets):
    return {
        "cloud_name": str(secrets["CLOUDINARY_CLOUD_NAME"]),
        "api_key": str(secrets["CLOUDINARY_API_KEY"]),
        "api_secret": str(secrets["CLOUDINARY_API_SECRET"]),
        "secure": True,
    }


def upload(raw, central_id, event_id, description, secrets):
    validate_image(raw)
    digest = hashlib.sha256(raw).hexdigest()
    public_id = f"eventos/{central_id}/{event_id}/{digest}"
    # Misma foto/evento produce el mismo recurso: un reintento no multiplica archivos.
    result = cloudinary.uploader.upload(
        BytesIO(raw), public_id=public_id, resource_type="image",
        type="authenticated", overwrite=False, unique_filename=False,
        **config(secrets),
    )
    return {
        "asset_id": result["asset_id"], "public_id": result["public_id"],
        "version_proveedor": str(result["version"]), "recurso_tipo": "image",
        "formato": result["format"], "bytes": result["bytes"],
        "sha256": digest, "descripcion": description,
    }


def signed_url(photo, secrets):
    return cloudinary.utils.cloudinary_url(
        photo["public_id"], version=photo.get("version_proveedor"),
        format=photo.get("formato"), resource_type="image", type="authenticated",
        sign_url=True, **config(secrets),
    )[0]
