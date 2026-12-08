import csv
import io
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile, status
import jwt
from sqlalchemy.orm import Session

from app.application.auth_use_cases import (
    AuthUseCases,
    BadRequestError,
    ConflictError,
    UnauthorizedError,
)
from app.application.dtos import (
    FaceEnrollRequest,
    FaceLoginRequest,
    PasswordLoginRequest,
    RefreshTokenRequest,
    RegisterRequest,
    TokenPairResponse,
    UserResponse,
    WebAuthnVerifyRequest,
)
from app.core.config import get_settings
from app.core.security import decode_access_token
from app.domain.enums import RoleEnum
from app.domain.strategies.face_strategy import FaceBiometricEngine, FaceProcessingError, LivenessCheckError
from app.domain.strategies.webauthn_strategy import WebAuthnProvider
from app.infrastructure.db.session import get_db
from app.infrastructure.messaging.kafka_producer import KafkaEventPublisher
from app.infrastructure.repositories.face_repo import SqlAlchemyFaceTemplateRepository
from app.infrastructure.repositories.token_repo import SqlAlchemyRefreshTokenRepository
from app.infrastructure.repositories.user_repo import SqlAlchemyUserRepository
from app.infrastructure.repositories.webauthn_repo import SqlAlchemyWebAuthnRepository

router = APIRouter(prefix="/auth", tags=["Authentication"])


def get_auth_use_cases(db: Session = Depends(get_db)) -> AuthUseCases:
    settings = get_settings()
    publisher = KafkaEventPublisher(
        enabled=settings.kafka_enabled,
        bootstrap_servers=settings.kafka_bootstrap_servers,
        user_registered_topic=settings.kafka_topic_user_registered,
        user_deleted_topic=settings.kafka_topic_user_deleted,
    )
    face_engine = FaceBiometricEngine()
    webauthn_provider = WebAuthnProvider(
        rp_id=settings.webauthn_rp_id,
        rp_name=settings.webauthn_rp_name,
        origin=settings.webauthn_origin,
    )
    return AuthUseCases(
        settings=settings,
        user_repo=SqlAlchemyUserRepository(db),
        face_repo=SqlAlchemyFaceTemplateRepository(db),
        webauthn_repo=SqlAlchemyWebAuthnRepository(db),
        token_repo=SqlAlchemyRefreshTokenRepository(db),
        event_publisher=publisher,
        face_engine=face_engine,
        webauthn_provider=webauthn_provider,
    )


def get_current_user_id(
    authorization: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> UUID:
    settings = get_settings()
    if authorization and authorization.startswith("Bearer "):
        token = authorization.removeprefix("Bearer ").strip()
        try:
            payload = decode_access_token(token, settings.jwt_secret_key, settings.jwt_algorithm)
            uid = payload.get("userId") or payload.get("sub")
            return UUID(str(uid))
        except (jwt.PyJWTError, ValueError):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Jeton invalide ou expiré.")
    if x_user_id:
        try:
            return UUID(x_user_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="En-tête X-User-Id invalide.")
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentification requise.")


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, use_cases: AuthUseCases = Depends(get_auth_use_cases)):
    try:
        return use_cases.register(
            matricule=payload.matricule,
            email=payload.email,
            password=payload.password,
            role=payload.role,
            first_name=payload.first_name,
            last_name=payload.last_name,
        )
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@router.post("/login", response_model=TokenPairResponse)
def login(payload: PasswordLoginRequest, use_cases: AuthUseCases = Depends(get_auth_use_cases)):
    try:
        return use_cases.login_password(email=payload.login_identifier, password=payload.password)
    except UnauthorizedError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))


@router.post("/refresh", response_model=TokenPairResponse)
def refresh(payload: RefreshTokenRequest, use_cases: AuthUseCases = Depends(get_auth_use_cases)):
    try:
        return use_cases.refresh_tokens(refresh_token=payload.refresh_token)
    except UnauthorizedError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))


@router.get("/me", response_model=UserResponse)
def me(user_id: UUID = Depends(get_current_user_id), use_cases: AuthUseCases = Depends(get_auth_use_cases)):
    try:
        return use_cases.get_me(user_id=user_id)
    except UnauthorizedError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))


@router.post("/face/enroll")
def face_enroll(
    payload: FaceEnrollRequest,
    user_id: UUID = Depends(get_current_user_id),
    use_cases: AuthUseCases = Depends(get_auth_use_cases),
):
    try:
        return use_cases.enroll_face(
            user_id=user_id,
            image_base64=payload.image_base64,
            frame_2_base64=payload.frame_2_base64,
            consent_given=payload.consent_given,
        )
    except (LivenessCheckError, FaceProcessingError, BadRequestError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))


@router.post("/face/login", response_model=TokenPairResponse)
def face_login(payload: FaceLoginRequest, use_cases: AuthUseCases = Depends(get_auth_use_cases)):
    try:
        return use_cases.login_face(
            email=payload.email,
            image_base64=payload.image_base64,
            frame_2_base64=payload.frame_2_base64,
        )
    except (LivenessCheckError, FaceProcessingError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))


@router.post("/webauthn/register/options")
def webauthn_register_options(
    user_id: UUID = Depends(get_current_user_id),
    use_cases: AuthUseCases = Depends(get_auth_use_cases),
):
    try:
        return use_cases.webauthn_register_options(user_id=user_id)
    except UnauthorizedError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))


@router.post("/webauthn/register/verify")
def webauthn_register_verify(
    payload: WebAuthnVerifyRequest,
    user_id: UUID = Depends(get_current_user_id),
    use_cases: AuthUseCases = Depends(get_auth_use_cases),
):
    try:
        return use_cases.webauthn_register_verify(user_id=user_id, credential=payload.credential)
    except (BadRequestError, UnauthorizedError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("/webauthn/login/options")
def webauthn_login_options(
    email: str | None = None,
    use_cases: AuthUseCases = Depends(get_auth_use_cases),
):
    return use_cases.webauthn_login_options(email=email)


@router.post("/webauthn/login/verify", response_model=TokenPairResponse)
def webauthn_login_verify(
    payload: WebAuthnVerifyRequest,
    use_cases: AuthUseCases = Depends(get_auth_use_cases),
):
    try:
        return use_cases.webauthn_login_verify(credential=payload.credential, email=payload.email)
    except UnauthorizedError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(user_id: UUID, use_cases: AuthUseCases = Depends(get_auth_use_cases)):
    try:
        use_cases.delete_user(user_id=user_id)
    except BadRequestError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.post("/admin/import-students", status_code=status.HTTP_201_CREATED)
async def import_students_csv(
    file: UploadFile = File(...),
    default_password: str = Form(default="Campus2026!"),
    authorization: str | None = Header(default=None),
    use_cases: AuthUseCases = Depends(get_auth_use_cases),
):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token administrateur requis.")

    content = (await file.read()).decode("utf-8-sig")
    lines = content.splitlines()
    if not lines:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Fichier CSV vide.")

    delimiter = ";" if ";" in lines[0] else ","
    reader = csv.DictReader(io.StringIO(content), delimiter=delimiter)

    created, errors = [], []
    for line_num, row in enumerate(reader, start=2):
        clean = {k.strip().lower(): (v.strip() if v else "") for k, v in row.items() if k}
        matricule = clean.get("matricule") or None
        email = clean.get("email")
        first_name = clean.get("first_name") or clean.get("prenom") or "Etudiant"
        last_name = clean.get("last_name") or clean.get("nom") or "Campus"

        if not email:
            errors.append({"line": line_num, "error": "Email manquant"})
            continue
        try:
            user = use_cases.register(
                matricule=matricule,
                email=email,
                password=default_password,
                role=RoleEnum.STUDENT,
                first_name=first_name,
                last_name=last_name,
            )
            created.append({"matricule": matricule, "email": email, "user_id": str(user.id)})
        except Exception as exc:
            errors.append({"line": line_num, "email": email, "error": str(exc)})

    return {
        "imported_count": len(created),
        "error_count": len(errors),
        "default_password_applied": default_password,
        "created": created,
        "errors": errors,
    }