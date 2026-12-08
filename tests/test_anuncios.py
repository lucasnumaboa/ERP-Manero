"""Anúncios do ERP AutoPost: registro, lista do que está no ar e o que precisa sair (produto vendido)."""
from conftest import sql


def test_registra_lista_e_marca_removido(cliente_api, vendedor, novo_produto):
    produto = novo_produto(estoque=2, nome="Produto Anuncio TesteAP")
    h = vendedor["headers"]
    sql("DELETE FROM anuncios")

    r = cliente_api.post("/api/anuncios/", json={"produto_id": produto["id"], "plataforma": "facebook",
                                                  "titulo": "Produto Anuncio TesteAP", "preco": 199.9}, headers=h)
    assert r.status_code == 201, r.text
    fb = r.json()
    assert fb["status"] == "ativo" and fb["produto_nome"] == "Produto Anuncio TesteAP" and fb["usuario_id"] == vendedor["id"]
    cliente_api.post("/api/anuncios/", json={"produto_id": produto["id"], "plataforma": "olx",
                                             "titulo": "Produto Anuncio TesteAP"}, headers=h)

    assert cliente_api.get("/api/anuncios/ativos-por-produto", headers=h).json() == {str(produto["id"]): ["facebook", "olx"]}
    assert len(cliente_api.get("/api/anuncios/?status=ativo", headers=h).json()) == 2
    assert [a["plataforma"] for a in cliente_api.get("/api/anuncios/?plataforma=olx", headers=h).json()] == ["olx"]

    r = cliente_api.put(f"/api/anuncios/{fb['id']}/removido", json={"observacao": "vendido"}, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "removido" and r.json()["data_remocao"]
    assert cliente_api.get("/api/anuncios/ativos-por-produto", headers=h).json() == {str(produto["id"]): ["olx"]}


def test_para_remover_traz_so_produto_sem_estoque_ou_desativado(cliente_api, vendedor, novo_produto):
    com_estoque = novo_produto(estoque=3, nome="Ainda Tem TesteAP")
    vendido = novo_produto(estoque=1, nome="Vendeu TesteAP")
    desativado = novo_produto(estoque=5, nome="Desativado TesteAP")
    sql("DELETE FROM anuncios")
    h = vendedor["headers"]
    for p in (com_estoque, vendido, desativado):
        cliente_api.post("/api/anuncios/", json={"produto_id": p["id"], "plataforma": "olx", "titulo": "x"}, headers=h)
    sql("UPDATE produtos SET estoque_atual = 0 WHERE id = %s", (vendido["id"],))
    sql("UPDATE produtos SET ativo = 0 WHERE id = %s", (desativado["id"],))

    ids = {a["produto_id"] for a in cliente_api.get("/api/anuncios/para-remover", headers=h).json()}
    assert ids == {vendido["id"], desativado["id"]}


def test_cada_usuario_ve_e_mexe_so_nos_anuncios_dele(cliente_api, admin, vendedor, novo_produto):
    """O Vitor (vendedor) não vê nem tira do ar o que o Administrador postou nas contas do Administrador."""
    vendeu = novo_produto(estoque=1, nome="Vendido Admin TesteAP")
    sql("DELETE FROM anuncios")
    do_admin = cliente_api.post("/api/anuncios/", json={"produto_id": vendeu["id"], "plataforma": "olx",
                                                         "titulo": "Vendido Admin TesteAP"}, headers=admin["headers"]).json()
    do_vendedor = cliente_api.post("/api/anuncios/", json={"produto_id": vendeu["id"], "plataforma": "facebook",
                                                            "titulo": "Vendido Admin TesteAP"}, headers=vendedor["headers"]).json()
    sql("UPDATE produtos SET estoque_atual = 0 WHERE id = %s", (vendeu["id"],))

    for quem, meu in ((vendedor, do_vendedor), (admin, do_admin)):
        h = quem["headers"]
        assert [a["id"] for a in cliente_api.get("/api/anuncios/", headers=h).json()] == [meu["id"]]
        assert [a["id"] for a in cliente_api.get("/api/anuncios/?status=ativo", headers=h).json()] == [meu["id"]]
        assert [a["id"] for a in cliente_api.get("/api/anuncios/para-remover", headers=h).json()] == [meu["id"]]
        assert cliente_api.get("/api/anuncios/ativos-por-produto", headers=h).json() == {str(vendeu["id"]): [meu["plataforma"]]}

    r = cliente_api.put(f"/api/anuncios/{do_admin['id']}/removido", json={}, headers=vendedor["headers"])
    assert r.status_code == 403
    assert sql("SELECT status FROM anuncios WHERE id = %s", (do_admin["id"],))[0]["status"] == "ativo"
    assert cliente_api.put(f"/api/anuncios/{do_vendedor['id']}/removido", json={}, headers=vendedor["headers"]).status_code == 200
    assert cliente_api.get("/api/anuncios/?status=removido", headers=vendedor["headers"]).json()[0]["id"] == do_vendedor["id"]
    assert cliente_api.get("/api/anuncios/?status=removido", headers=admin["headers"]).json() == []


def test_escolhas_do_que_postar_sao_de_cada_usuario(cliente_api, admin, vendedor, novo_produto):
    a, b = novo_produto(estoque=1, nome="Escolha A TesteAP"), novo_produto(estoque=1, nome="Escolha B TesteAP")
    sql("UPDATE produtos SET post_facebook = 1, post_olx = 0 WHERE id IN (%s, %s)", (a["id"], b["id"]))
    hv, ha = vendedor["headers"], admin["headers"]
    sql("DELETE FROM autopost_escolhas")
    assert cliente_api.get("/api/anuncios/escolhas", headers=hv).json() == {}

    # o "marcar todos" vai numa chamada só
    r = cliente_api.put("/api/anuncios/escolhas", json={"itens": [
        {"produto_id": a["id"], "plataforma": "facebook", "ligado": False},
        {"produto_id": a["id"], "plataforma": "olx", "ligado": True},
        {"produto_id": b["id"], "plataforma": "olx", "ligado": True}]}, headers=hv)
    assert r.status_code == 200 and r.json()["quantidade"] == 3
    assert cliente_api.get("/api/anuncios/escolhas", headers=hv).json() == {
        str(a["id"]): {"facebook": False, "olx": True}, str(b["id"]): {"olx": True}}
    cliente_api.put("/api/anuncios/escolhas", json={"itens": [{"produto_id": b["id"], "plataforma": "olx", "ligado": False}]},
                    headers=hv)
    assert cliente_api.get("/api/anuncios/escolhas", headers=hv).json()[str(b["id"])] == {"olx": False}

    # não mexe no cadastro do produto nem nas escolhas do admin
    assert sql("SELECT post_facebook, post_olx FROM produtos WHERE id = %s", (a["id"],))[0] == {"post_facebook": 1, "post_olx": 0}
    assert cliente_api.get("/api/anuncios/escolhas", headers=ha).json() == {}

    assert cliente_api.put("/api/anuncios/escolhas", json={"itens": [{"produto_id": a["id"], "plataforma": "ml", "ligado": True}]},
                           headers=hv).status_code == 400
    assert cliente_api.put("/api/anuncios/escolhas", json={"itens": [{"produto_id": 999999999, "plataforma": "olx", "ligado": True}]},
                           headers=hv).status_code == 404
    assert cliente_api.put("/api/anuncios/escolhas", json={"itens": []}, headers=hv).status_code == 422
    assert cliente_api.get("/api/anuncios/escolhas").status_code == 401


def test_validacoes(cliente_api, vendedor):
    h = vendedor["headers"]
    assert cliente_api.post("/api/anuncios/", json={"produto_id": 1, "plataforma": "mercadolivre", "titulo": "x"},
                            headers=h).status_code == 400
    assert cliente_api.post("/api/anuncios/", json={"produto_id": 999999999, "plataforma": "olx", "titulo": "x"},
                            headers=h).status_code == 404
    assert cliente_api.put("/api/anuncios/999999999/removido", json={}, headers=h).status_code == 404
    assert cliente_api.get("/api/anuncios/").status_code == 401
