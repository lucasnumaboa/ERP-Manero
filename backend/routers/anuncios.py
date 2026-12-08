"""
Anúncios publicados pelo ERP AutoPost (app em autopost/) no Facebook Marketplace e na OLX.

O app registra aqui cada anúncio que publica. Com isso o ERP sabe onde cada produto está anunciado (evita
anunciar duas vezes) e quais anúncios precisam sair do ar porque o produto vendeu (estoque zerado) ou foi
desativado — o app busca essa lista em /para-remover, exclui no site e marca como removido.

Cada usuário posta com o Facebook e a OLX dele, no AutoPost do computador dele. Por isso tudo aqui é só do usuário
logado: ele vê, tira do ar e marca como removido apenas os anúncios que ele mesmo publicou (os de outro usuário
estão nas contas do outro). O mesmo vale para as escolhas do que postar (/escolhas, tabela autopost_escolhas): sem
escolha gravada, vale o post_facebook / post_olx do cadastro do produto.
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from auth import get_current_user
from database import get_db_cursor
from models import UserInDB

router = APIRouter()

PLATAFORMAS = ("facebook", "olx")


class NovoAnuncio(BaseModel):
    produto_id: int
    plataforma: str = Field(..., description="facebook ou olx")
    titulo: str = Field(..., min_length=1, max_length=255)
    preco: Optional[float] = None
    link: Optional[str] = Field(None, max_length=500)
    observacao: Optional[str] = Field(None, max_length=500)


class Remocao(BaseModel):
    observacao: Optional[str] = Field(None, max_length=500)


class Escolha(BaseModel):
    produto_id: int
    plataforma: str = Field(..., description="facebook ou olx")
    ligado: bool


class Escolhas(BaseModel):
    itens: List[Escolha] = Field(..., min_length=1, max_length=5000)


_SELECT = """
    SELECT a.id, a.produto_id, a.plataforma, a.titulo, a.preco, a.link, a.status, a.observacao,
           a.data_publicacao, a.data_remocao, a.usuario_id, u.nome AS usuario_nome,
           p.codigo AS produto_codigo, p.nome AS produto_nome, p.estoque_atual, p.ativo AS produto_ativo
    FROM anuncios a
    JOIN produtos p ON p.id = a.produto_id
    LEFT JOIN usuarios u ON u.id = a.usuario_id
"""


def _formatar(a: dict) -> dict:
    for campo in ("data_publicacao", "data_remocao"):
        if a.get(campo):
            a[campo] = a[campo].isoformat()
    if a.get("preco") is not None:
        a["preco"] = float(a["preco"])
    a["produto_ativo"] = bool(a.get("produto_ativo"))
    return a


@router.get("/")
async def listar_anuncios(
    status_: Optional[str] = Query(None, alias="status", description="ativo, removido"),
    produto_id: Optional[int] = None,
    plataforma: Optional[str] = None,
    limite: int = Query(500, ge=1, le=5000),
    current_user: UserInDB = Depends(get_current_user),
):
    condicoes, params = ["a.usuario_id = %s"], [current_user.id]
    if status_:
        condicoes.append("a.status = %s")
        params.append(status_)
    if produto_id:
        condicoes.append("a.produto_id = %s")
        params.append(produto_id)
    if plataforma:
        condicoes.append("a.plataforma = %s")
        params.append(plataforma)
    where = f"WHERE {' AND '.join(condicoes)}"
    with get_db_cursor() as cursor:
        cursor.execute(f"{_SELECT} {where} ORDER BY a.data_publicacao DESC, a.id DESC LIMIT %s", (*params, limite))
        return [_formatar(a) for a in cursor.fetchall()]


@router.get("/para-remover")
async def anuncios_para_remover(current_user: UserInDB = Depends(get_current_user)):
    """Anúncios do usuário no ar de produtos que não podem mais ser vendidos: sem estoque ou desativados."""
    with get_db_cursor() as cursor:
        cursor.execute(f"{_SELECT} WHERE a.usuario_id = %s AND a.status = 'ativo' "
                       "AND (p.estoque_atual <= 0 OR p.ativo = 0) ORDER BY a.data_publicacao", (current_user.id,))
        return [_formatar(a) for a in cursor.fetchall()]


@router.get("/ativos-por-produto")
async def ativos_por_produto(current_user: UserInDB = Depends(get_current_user)):
    """{produto_id: ["facebook", "olx"]} só com os anúncios do usuário no ar — onde cada produto está anunciado
    nas contas dele."""
    with get_db_cursor() as cursor:
        cursor.execute("SELECT produto_id, plataforma FROM anuncios WHERE status = 'ativo' AND usuario_id = %s",
                       (current_user.id,))
        resultado = {}
        for linha in cursor.fetchall():
            plataformas = resultado.setdefault(str(linha["produto_id"]), [])
            if linha["plataforma"] not in plataformas:
                plataformas.append(linha["plataforma"])
        return resultado


@router.post("/", status_code=status.HTTP_201_CREATED)
async def registrar_anuncio(anuncio: NovoAnuncio, current_user: UserInDB = Depends(get_current_user)):
    if anuncio.plataforma not in PLATAFORMAS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Plataforma deve ser uma de: {', '.join(PLATAFORMAS)}")
    with get_db_cursor(commit=True) as cursor:
        cursor.execute("SELECT id FROM produtos WHERE id = %s", (anuncio.produto_id,))
        if not cursor.fetchone():
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Produto não encontrado")
        cursor.execute(
            "INSERT INTO anuncios (produto_id, plataforma, titulo, preco, link, observacao, usuario_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (anuncio.produto_id, anuncio.plataforma, anuncio.titulo.strip(), anuncio.preco, anuncio.link,
             anuncio.observacao, current_user.id),
        )
        novo_id = cursor.lastrowid
    with get_db_cursor() as cursor:
        cursor.execute(f"{_SELECT} WHERE a.id = %s", (novo_id,))
        return _formatar(cursor.fetchone())


@router.put("/{anuncio_id}/removido")
async def marcar_removido(anuncio_id: int, remocao: Remocao = Remocao(),
                          current_user: UserInDB = Depends(get_current_user)):
    with get_db_cursor(commit=True) as cursor:
        cursor.execute("SELECT usuario_id FROM anuncios WHERE id = %s", (anuncio_id,))
        anuncio = cursor.fetchone()
        if not anuncio:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Anúncio não encontrado")
        if anuncio["usuario_id"] != current_user.id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Este anúncio é de outro usuário (está na conta dele)")
        cursor.execute(
            "UPDATE anuncios SET status = 'removido', data_remocao = NOW(), "
            "observacao = COALESCE(%s, observacao) WHERE id = %s",
            (remocao.observacao, anuncio_id),
        )
    with get_db_cursor() as cursor:
        cursor.execute(f"{_SELECT} WHERE a.id = %s", (anuncio_id,))
        return _formatar(cursor.fetchone())


@router.get("/escolhas")
async def minhas_escolhas(current_user: UserInDB = Depends(get_current_user)):
    """{produto_id: {"facebook": true, "olx": false}} só com o que o usuário já escolheu no AutoPost."""
    with get_db_cursor() as cursor:
        cursor.execute("SELECT produto_id, plataforma, ligado FROM autopost_escolhas WHERE usuario_id = %s",
                       (current_user.id,))
        resultado = {}
        for linha in cursor.fetchall():
            resultado.setdefault(str(linha["produto_id"]), {})[linha["plataforma"]] = bool(linha["ligado"])
        return resultado


@router.put("/escolhas")
async def salvar_escolhas(escolhas: Escolhas, current_user: UserInDB = Depends(get_current_user)):
    """Grava o que o usuário quer postar na conta dele (uma ou várias escolhas de uma vez, numa transação só).
    Não mexe no cadastro do produto nem nas escolhas dos outros usuários."""
    if any(e.plataforma not in PLATAFORMAS for e in escolhas.itens):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Plataforma deve ser uma de: {', '.join(PLATAFORMAS)}")
    ids = sorted({e.produto_id for e in escolhas.itens})
    with get_db_cursor(commit=True) as cursor:
        cursor.execute(f"SELECT id FROM produtos WHERE id IN ({', '.join(['%s'] * len(ids))})", ids)
        faltando = set(ids) - {linha["id"] for linha in cursor.fetchall()}
        if faltando:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Produto não encontrado: {', '.join(map(str, sorted(faltando)))}")
        cursor.executemany(
            "INSERT INTO autopost_escolhas (usuario_id, produto_id, plataforma, ligado) VALUES (%s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE ligado = VALUES(ligado)",
            [(current_user.id, e.produto_id, e.plataforma, e.ligado) for e in escolhas.itens],
        )
    return {"ok": True, "quantidade": len(escolhas.itens)}
