import base64
import os
import secrets

from io import BytesIO
from pathlib import Path
from typing import Dict
from fastapi import UploadFile, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func, desc
from starlette import status
from PIL import Image
from weasyprint import HTML
from jinja2 import Template
from api.v1 import const
from api.v1.base.base import _delete, _create, _update, Object
from api.v1.models import models_user
from api.v1.services import antivirus, document_storage, kyc_storage, pdf_inspector, uploads


def _delete_all_other_types_images(current_user, db, types_to_delete):
    for ft in types_to_delete:
        db_files = db.query(models_user.UserDataDocuments).filter(models_user.UserDataDocuments.user_id == current_user.id).filter(models_user.UserDataDocuments.file_type == ft).all()
        if db_files:
            for db_file in db_files:
                _delete_file_in_folder(db_file.file, is_public=False)
                _delete(db=db, obj_delete=db_file)


def _delete_file_if_exists_for_person(current_user, db, file_type):
    types_to_delete = [const.FILE_TYPE_DNI_BACK,
                       const.FILE_TYPE_DNI_FRONT,
                       const.FILE_TYPE_DRIVE_LICENSE_BACK,
                       const.FILE_TYPE_DRIVE_LICENSE_FRONT,
                       const.FILE_TYPE_RESIDENCE_CARD_BACK,
                       const.FILE_TYPE_RESIDENCE_CARD_FRONT,
                       const.FILE_TYPE_PASSPORT_EU_BACK,
                       const.FILE_TYPE_PASSPORT_EU_FRONT,
                       const.FILE_TYPE_PASSPORT_OUTSIDE_EU_FRONT, ]
    if file_type == const.FILE_TYPE_DNI_FRONT:
        types_to_delete.remove(const.FILE_TYPE_DNI_BACK)
    elif file_type == const.FILE_TYPE_DNI_BACK:
        types_to_delete.remove(const.FILE_TYPE_DNI_FRONT)
    elif file_type == const.FILE_TYPE_DRIVE_LICENSE_FRONT:
        types_to_delete.remove(const.FILE_TYPE_DRIVE_LICENSE_BACK)
    elif file_type == const.FILE_TYPE_DRIVE_LICENSE_BACK:
        types_to_delete.remove(const.FILE_TYPE_DRIVE_LICENSE_FRONT)
    elif file_type == const.FILE_TYPE_RESIDENCE_CARD_FRONT:
        types_to_delete.remove(const.FILE_TYPE_RESIDENCE_CARD_BACK)
    elif file_type == const.FILE_TYPE_RESIDENCE_CARD_BACK:
        types_to_delete.remove(const.FILE_TYPE_RESIDENCE_CARD_FRONT)
    elif file_type == const.FILE_TYPE_PASSPORT_EU_FRONT:
        types_to_delete.remove(const.FILE_TYPE_PASSPORT_EU_BACK)
    elif file_type == const.FILE_TYPE_PASSPORT_EU_BACK:
        types_to_delete.remove(const.FILE_TYPE_PASSPORT_EU_FRONT)

    return _delete_all_other_types_images(current_user, db, types_to_delete)


def _delete_file_if_exists_for_legal_representative(current_user, db, file_type):
    types_to_delete = [const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_DNI_BACK,
                       const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_DNI_FRONT,
                       const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_DRIVE_LICENSE_BACK,
                       const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_DRIVE_LICENSE_FRONT,
                       const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_PASSPORT_EU_BACK,
                       const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_PASSPORT_EU_FRONT,
                       const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_RESIDENCE_CARD_BACK,
                       const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_RESIDENCE_CARD_FRONT
                       ]
    if file_type == const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_DNI_FRONT:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_DNI_BACK)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_DNI_BACK:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_DNI_FRONT)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_DRIVE_LICENSE_FRONT:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_DRIVE_LICENSE_BACK)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_DRIVE_LICENSE_BACK:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_DRIVE_LICENSE_FRONT)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_PASSPORT_EU_FRONT:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_PASSPORT_EU_BACK)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_PASSPORT_EU_BACK:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_PASSPORT_EU_FRONT)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_RESIDENCE_CARD_FRONT:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_RESIDENCE_CARD_BACK)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_RESIDENCE_CARD_BACK:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_RESIDENCE_CARD_FRONT)

    # borramos el fichero si existe para el usuario
    _delete_all_other_types_images(current_user, db, types_to_delete)


def _delete_file_if_exists_for_legal_person_holder_1(current_user, db, file_type):
    types_to_delete = [const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_DNI_BACK,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_DNI_FRONT,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_DRIVE_LICENSE_BACK,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_DRIVE_LICENSE_FRONT,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_PASSPORT_EU_BACK,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_PASSPORT_EU_FRONT,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_RESIDENCE_CARD_BACK,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_RESIDENCE_CARD_FRONT
                       ]
    if file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_DNI_FRONT:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_DNI_BACK)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_DNI_BACK:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_DNI_FRONT)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_DRIVE_LICENSE_FRONT:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_DRIVE_LICENSE_BACK)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_DRIVE_LICENSE_BACK:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_DRIVE_LICENSE_FRONT)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_PASSPORT_EU_FRONT:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_PASSPORT_EU_BACK)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_PASSPORT_EU_BACK:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_PASSPORT_EU_FRONT)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_RESIDENCE_CARD_FRONT:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_RESIDENCE_CARD_BACK)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_RESIDENCE_CARD_BACK:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_RESIDENCE_CARD_FRONT)

    # borramos el fichero si existe para el usuario
    _delete_all_other_types_images(current_user, db, types_to_delete)


def _delete_file_if_exists_for_legal_person_holder_2(current_user, db, file_type):
    types_to_delete = [const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_DNI_BACK,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_DNI_FRONT,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_DRIVE_LICENSE_BACK,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_DRIVE_LICENSE_FRONT,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_PASSPORT_EU_BACK,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_PASSPORT_EU_FRONT,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_RESIDENCE_CARD_BACK,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_RESIDENCE_CARD_FRONT
                       ]
    if file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_DNI_FRONT:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_DNI_BACK)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_DNI_BACK:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_DNI_FRONT)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_DRIVE_LICENSE_FRONT:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_DRIVE_LICENSE_BACK)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_DRIVE_LICENSE_BACK:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_DRIVE_LICENSE_FRONT)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_PASSPORT_EU_FRONT:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_PASSPORT_EU_BACK)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_PASSPORT_EU_BACK:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_PASSPORT_EU_FRONT)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_RESIDENCE_CARD_FRONT:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_RESIDENCE_CARD_BACK)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_RESIDENCE_CARD_BACK:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_RESIDENCE_CARD_FRONT)

    # borramos el fichero si existe para el usuario
    _delete_all_other_types_images(current_user, db, types_to_delete)


def _delete_file_if_exists_for_legal_person_holder_3(current_user, db, file_type):
    types_to_delete = [const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_DNI_BACK,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_DNI_FRONT,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_DRIVE_LICENSE_BACK,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_DRIVE_LICENSE_FRONT,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_PASSPORT_EU_BACK,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_PASSPORT_EU_FRONT,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_RESIDENCE_CARD_BACK,
                       const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_RESIDENCE_CARD_FRONT
                       ]
    if file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_DNI_FRONT:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_DNI_BACK)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_DNI_BACK:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_DNI_FRONT)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_DRIVE_LICENSE_FRONT:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_DRIVE_LICENSE_BACK)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_DRIVE_LICENSE_BACK:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_DRIVE_LICENSE_FRONT)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_PASSPORT_EU_FRONT:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_PASSPORT_EU_BACK)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_PASSPORT_EU_BACK:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_PASSPORT_EU_FRONT)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_RESIDENCE_CARD_FRONT:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_RESIDENCE_CARD_BACK)
    elif file_type == const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_RESIDENCE_CARD_BACK:
        types_to_delete.remove(const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_RESIDENCE_CARD_FRONT)

    _delete_all_other_types_images(current_user, db, types_to_delete)


def _delete_file_if_exists_proof_iban(current_user, db):
    types_to_delete = [const.FILE_TYPE_PROOF_IBAN]

    # borramos el fichero si existe para el usuario
    _delete_all_other_types_images(current_user, db, types_to_delete)


def _delete_file_if_exists_for_user(current_user, db, file_type):
    if 2 <= file_type <= 11:
        _delete_file_if_exists_for_person(current_user, db, file_type)
    elif 20 <= file_type <= 27:
        _delete_file_if_exists_for_legal_representative(current_user, db, file_type)
    elif 30 <= file_type <= 37:
        _delete_file_if_exists_for_legal_person_holder_1(current_user, db, file_type)
    elif 40 <= file_type <= 47:
        _delete_file_if_exists_for_legal_person_holder_2(current_user, db, file_type)
    elif 50 <= file_type <= 57:
        _delete_file_if_exists_for_legal_person_holder_3(current_user, db, file_type)
    elif 58 <= file_type <= 60:
        _delete_all_other_types_images(current_user, db, [file_type])
    elif file_type == 61:
        _delete_file_if_exists_proof_iban(current_user, db)


def _store_and_save_kyc_file(current_user, db, file, file_type, my_folder, name):
    """Store a KYC upload encrypted, with no plaintext left behind (task 11.5).

    The upload still goes through the single 11.4 pipeline
    (`_prepare_upload`: bounded streaming, magic bytes, antivirus, PDF/image
    bounds) but the plaintext is written to a private work directory and
    shredded as soon as `kyc_storage` has produced the ciphertext. The row stores
    the storage key (`kyc/<user>/<uuid>.kyc`), never a filesystem path under
    `public/`.

    `my_folder` is kept in the signature for the existing callers but is no
    longer used: the destination is decided by `KYC_STORAGE_ROOT` and the user
    id, so the same call cannot accidentally write outside the encrypted volume.

    Vault Transit being unavailable aborts the upload (`503` via the endpoint):
    storing the file unencrypted is not an option.
    """
    root = kyc_storage.ensure_layout()
    work_name = f"{name or 'kyc'}-{secrets.token_hex(8)}"
    plaintext_path, mime = _prepare_upload(
        uploaded_file=file,
        work_dir=root / ".tmp",
        valid_file_type="both",
        base_name=work_name,
    )

    try:
        stored = kyc_storage.store_document(
            user_id=current_user.id,
            source=plaintext_path,
            mime=mime,
            file_type=file_type,
        )
    except kyc_storage.KycStorageUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.KYC storage is unavailable",
        ) from exc
    finally:
        kyc_storage.shred_plaintext(plaintext_path)

    obj_in = Object()
    obj_in.user_id = current_user.id
    obj_in.file = stored.key
    obj_in.file_type = file_type
    obj_in.document_type = stored.document_type
    return _create(db=db, obj_in=obj_in, table='users_data_documents')


def _prepare_upload(
        uploaded_file: UploadFile,
        work_dir: Path,
        valid_file_type: str,
        base_name: str,
) -> tuple[Path, str]:
    """Run the 11.4 pipeline and return `(path, mime)` inside `work_dir`.

    Steps, in order: bounded streaming, magic bytes plus libmagic, antivirus,
    then PDF bounds or image re-encoding. The returned path is the validated
    file; the caller decides whether it is published or encrypted and shredded.
    Every failure removes the partial file.
    """
    partial = Path(work_dir) / f"{base_name}.part"

    try:
        uploads.stream_upload_to_path(uploaded_file, partial)
        file_type = uploads.validate_magic_bytes(partial, valid_file_type)
        antivirus.scan_upload(partial)

        if file_type == uploads.PDF:
            _validate_pdf(partial)
            final = Path(work_dir) / f"{base_name}.pdf"
            os.replace(partial, final)
            return final, file_type

        file_ext = _normalise_image(partial, str(Path(work_dir) / base_name), file_type)
        return Path(work_dir) / f"{base_name}.{file_ext}", file_type
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def _create_file_in_folder(
        uploaded_file: UploadFile,
        my_folder: str,
        valid_file_type: str,
        is_private: bool = False,
        name: str = ''
):
    """Validate an upload and store it under a random name.

    Everything an uploaded file touches happens in this order (task 11.4):

    1. bounded streaming to `<name>.part` — the size limit is enforced while
       copying, not after (`uploads.stream_upload_to_path`);
    2. magic-byte signature, then libmagic confirmation
       (`uploads.validate_magic_bytes`);
    3. the antivirus hook, when one is configured (`antivirus.scan_upload`);
    4. PDF page/pixel/side/ratio/time bounds in an isolated worker
       (`pdf_inspector.validate_pdf_path`), or the image pixel bound and
       re-encode;
    5. only then is the file renamed to its final name.

    On any failure the `.part` file and any half-written output are removed, so
    a rejected upload leaves nothing on disk. The accepted MIME set and the
    stored extension are unchanged from before this change.

    KYC files do not go through here any more: `_store_and_save_kyc_file`
    reuses `_prepare_upload` and then encrypts the validated file.
    """
    if valid_file_type not in ['image', 'document', 'both']:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid file type")

    # ponemos un nombre aleatorio al fichero
    file_name_1 = secrets.randbelow(1000000000001)
    file_name_2 = secrets.randbelow(1000000000001)

    my_folder = f"{'private' if is_private else 'public'}/{my_folder}/"
    os.makedirs(my_folder, exist_ok=True)

    file_name = f"{name}_{file_name_1}_{file_name_2}"

    final_path, _mime = _prepare_upload(
        uploaded_file=uploaded_file,
        work_dir=Path(my_folder),
        valid_file_type=valid_file_type,
        base_name=file_name,
    )
    return final_path.name



def _image_max_pixels() -> int:
    import config

    return max(1, int(config.settings.UPLOAD_IMAGE_MAX_PIXELS))


def _validate_pdf(partial: Path) -> None:
    """Run the bounded PDF inspection and map its outcome to an HTTP error.

    A breached bound and an unreadable file are both the uploader's problem
    (`422`); a missing poppler, a crashed worker or a full queue is ours (`503`),
    and it still refuses the file rather than storing something uninspected.
    """
    try:
        pdf_inspector.validate_pdf_path(partial)
    except (pdf_inspector.PdfLimitExceeded, pdf_inspector.PdfInvalid) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="server.PDF is not acceptable",
        ) from exc
    except pdf_inspector.PdfProcessingBusy as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Upload processing is busy",
            headers={"Retry-After": "5"},
        ) from exc
    except pdf_inspector.PdfInspectorUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.PDF processing unavailable",
        ) from exc


def _stream_and_validate_pdf(uploaded_file: UploadFile, destination: Path) -> None:
    """Stream an uploaded PDF to `destination` and apply the stored-file bounds.

    For endpoints that parse a PDF without keeping it (`users.get_image_from_pdf`).
    Same order as `_create_file_in_folder`: size, magic bytes, antivirus, bounds.
    """
    uploads.stream_upload_to_path(uploaded_file, destination)
    uploads.validate_magic_bytes(destination, "document")
    antivirus.scan_upload(destination)
    _validate_pdf(destination)


def _normalise_image(partial: Path, file_location: str, file_type: str) -> str:
    """Bound the decode, downscale and re-encode an image upload.

    `Image.open` reads the header lazily, so the pixel check happens before the
    full decode and before `thumbnail`, which is the operation that would
    allocate the bitmap.
    """
    limit = _image_max_pixels()
    file_ext = file_type.split("/")[-1]
    compressed_location = Path(f"{file_location}.{file_ext}")
    try:
        with Image.open(partial) as img:
            width, height = img.size
            if width * height > limit:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="server.Image dimensions are too large",
                )

            # Convertir a modo RGB si es necesario (para evitar problemas con GIF y PNG con transparencias)
            if img.mode in ("RGBA", "P"):
                img = img.convert("RGB")

            # Redimensionar si excede el tamaño máximo
            img.thumbnail((800, 800))

            if file_ext == "jpeg":
                img.save(compressed_location, "JPEG", quality=85)
            elif file_ext == "png":
                img.save(compressed_location, "PNG", optimize=True)
            elif file_ext == "gif":
                img.save(compressed_location, "GIF")
            else:  # pragma: no cover - the magic-byte allowlist has no others
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="server.Image type is not supported",
                )
    except BaseException:
        compressed_location.unlink(missing_ok=True)
        partial.unlink(missing_ok=True)
        raise

    partial.unlink(missing_ok=True)
    return file_ext


def _delete_file_in_folder(path_file: str, is_public: bool = True):
    # KYC documents are ciphertext keyed as `kyc/<user>/<uuid>.kyc`; deleting
    # them means overwrite + unlink and dropping the sidecar, not `os.remove`.
    if not is_public and kyc_storage.is_encrypted_key(path_file):
        kyc_storage.delete_document(path_file)
        return {"ok": True}

    # Payment proofs and supporting documents use `documents/<kind>/...`.
    if not is_public and document_storage.is_encrypted_key(path_file):
        document_storage.delete_document(path_file)
        return {"ok": True}

    try:
        # print(f'se elimina el fichero {path_file}')
        target = f"public/{path_file}" if is_public else f"private/{path_file}"
        # `exists` returns False for an over-long or unrepresentable name (a
        # legacy inline base64 row has no file on disk), so deletion stays
        # idempotent instead of turning a row removal into a 500.
        if os.path.exists(target):
            os.remove(target)
    finally:
        pass

    return {"ok": True}


def _save_upload_files_user(
        db: Session,
        user_id: int,
        
        files: Dict[str, str] = None,
        file_type: int = None,
        file: UploadFile = None,
):
    # si solo viene un fichero

    if file_type is not None and file:
        _save_upload_file_user_aux(db=db, user_id=user_id, file_type=file_type, file=file)

    # si vienen muchos ficheros
    if files:
        for file_type, file in files.items():
            # tranfrom  base64 to  UploadFile
            file = UploadFile(filename=file_type, file=BytesIO(base64.b64decode(file.split(',')[1])))

            file_type = int(file_type)
            _save_upload_file_user_aux(db=db, user_id=user_id, file_type=file_type, file=file)


def _save_upload_file_user_aux(
        db: Session,
        user_id: int,
        
        file_type: int = None,
        file: UploadFile = None,
):
    # se crea la imagen el la carpeta publica del servidor
    my_folder = f"upload_files/earastellar/users/{user_id}"

    file_types_data = {
        const.FILE_TYPE_DNI_BACK: 'dni_back',
        const.FILE_TYPE_DNI_FRONT: 'dni_front',
        const.FILE_TYPE_DRIVE_LICENSE_BACK: 'drive_license_back',
        const.FILE_TYPE_DRIVE_LICENSE_FRONT: 'drive_license_front',
        const.FILE_TYPE_RESIDENCE_CARD_BACK: 'residence_card_back',
        const.FILE_TYPE_RESIDENCE_CARD_FRONT: 'residence_card_front',
        const.FILE_TYPE_PASSPORT_EU_BACK: 'passport_eu_back',
        const.FILE_TYPE_PASSPORT_EU_FRONT: 'passport_eu_front',
        const.FILE_TYPE_PASSPORT_OUTSIDE_EU_FRONT: 'passport_outside_eu_front',
        const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_DNI_BACK: 'legal_person_representative_dni_back',
        const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_DNI_FRONT: 'legal_person_representative_dni_front',
        const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_DRIVE_LICENSE_BACK: 'legal_person_representative_drive_license_back',
        const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_DRIVE_LICENSE_FRONT: 'legal_person_representative_drive_license_front',
        const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_RESIDENCE_CARD_BACK: 'legal_person_representative_residence_card_back',
        const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_RESIDENCE_CARD_FRONT: 'legal_person_representative_residence_card_front',
        const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_PASSPORT_EU_BACK: 'legal_person_representative_passport_eu_back',
        const.FILE_TYPE_LEGAL_PERSON_REPRESENTATIVE_PASSPORT_EU_FRONT: 'legal_person_representative_passport_eu_front',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_DNI_BACK: 'legal_person_holder_1_dni_back',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_DNI_FRONT: 'legal_person_holder_1_dni_front',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_DRIVE_LICENSE_BACK: 'legal_person_holder_1_drive_license_back',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_DRIVE_LICENSE_FRONT: 'legal_person_holder_1_drive_license_front',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_RESIDENCE_CARD_BACK: 'legal_person_holder_1_residence_card_back',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_RESIDENCE_CARD_FRONT: 'legal_person_holder_1_residence_card_front',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_PASSPORT_EU_BACK: 'legal_person_holder_1_passport_eu_back',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_1_PASSPORT_EU_FRONT: 'legal_person_holder_1_passport_eu_front',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_DNI_BACK: 'legal_person_holder_2_dni_back',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_DNI_FRONT: 'legal_person_holder_2_dni_front',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_DRIVE_LICENSE_BACK: 'legal_person_holder_2_drive_license_back',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_DRIVE_LICENSE_FRONT: 'legal_person_holder_2_drive_license_front',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_RESIDENCE_CARD_BACK: 'legal_person_holder_2_residence_card_back',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_RESIDENCE_CARD_FRONT: 'legal_person_holder_2_residence_card_front',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_PASSPORT_EU_BACK: 'legal_person_holder_2_passport_eu_back',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_2_PASSPORT_EU_FRONT: 'legal_person_holder_2_passport_eu_front',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_DNI_BACK: 'legal_person_holder_3_dni_back',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_DNI_FRONT: 'legal_person_holder_3_dni_front',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_DRIVE_LICENSE_BACK: 'legal_person_holder_3_drive_license_back',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_DRIVE_LICENSE_FRONT: 'legal_person_holder_3_drive_license_front',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_RESIDENCE_CARD_BACK: 'legal_person_holder_3_residence_card_back',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_RESIDENCE_CARD_FRONT: 'legal_person_holder_3_residence_card_front',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_PASSPORT_EU_BACK: 'legal_person_holder_3_passport_eu_back',
        const.FILE_TYPE_LEGAL_PERSON_HOLDER_3_PASSPORT_EU_FRONT: 'legal_person_holder_3_passport_eu_front',
        const.FILE_TYPE_CERTIFICATE_OF_INCORPORATION: 'certificate_of_incorporation',
        const.FILE_TYPE_ARTICLES_OF_ASSOCIATION: 'articles_of_association',
        const.FILE_TYPE_DEEPS_OF_INCORPORATION: 'deeps_of_incorporation',
        const.FILE_TYPE_PROOF_IBAN: 'proof_of_iban'
    }

    # se recupera al usuario
    q = db.query(models_user.User)
    q = q.filter(models_user.User.id == user_id)
    user_db = q.first()

    if file_type == const.FILE_TYPE_PROFILE:  # foto de perfil
        obj_in = Object()
        _delete_file_in_folder(user_db.file_profile)
        file_aux_name = _create_file_in_folder(uploaded_file=file, my_folder=my_folder, valid_file_type='image', name='profile')
        file_aux = f'{my_folder}/{file_aux_name}'
        obj_in.file_profile = file_aux
        _update(db, db_obj=user_db, obj_in=obj_in)
    elif file_type == const.FILE_TYPE_PROFILE_TOP:  # foto top de perfil
        obj_in = Object()
        _delete_file_in_folder(user_db.file_top)
        file_aux_name = _create_file_in_folder(uploaded_file=file, my_folder=my_folder, valid_file_type='image', name='file_top')
        file_aux = f'{my_folder}/{file_aux_name}'
        obj_in.file_top = file_aux
        _update(db, db_obj=user_db, obj_in=obj_in)
    elif file_type == const.FILE_TYPE_SELFIE:  # selfie
        _delete_file_if_exists_for_user(user_db, db, file_type)

        # The selfie is biometric KYC data, so it is encrypted like every other
        # KYC document, not written to `private/` in the clear.
        _store_and_save_kyc_file(user_db, db, file, file_type, my_folder, 'selfie')
    elif file_type in file_types_data.keys():
        if const.FILE_TYPE_PROOF_IBAN == file_type:
            pass
        else:
            if user_db.kyc_valid == 1:
                raise HTTPException(status_code=status.HTTP_406_NOT_ACCEPTABLE, detail="server.The user does have a valid kyc")


        _delete_file_if_exists_for_user(user_db, db, file_type)

        _store_and_save_kyc_file(user_db, db, file, file_type, my_folder, file_types_data[file_type])

    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Server.Error")


