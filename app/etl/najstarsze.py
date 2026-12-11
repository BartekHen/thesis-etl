"""Diagnostyka: od kiedy Allegro API zwraca zamowienia dla danego konta.
Uzycie: python -m app.etl.najstarsze --channel 1"""
import argparse
from app.auth import get_access_token
from app.http import allegro_get

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--channel", type=int, required=True)
    ch = p.parse_args().channel
    token = get_access_token(ch)
    # sortowanie rosnaco po dacie zakupu -> pierwszy wynik = najstarsze zamowienie
    data = allegro_get("/order/checkout-forms", token,
                       {"limit": 1, "sort": "lineItems.boughtAt"})
    forms = data.get("checkoutForms", [])
    print(f"Kanal {ch}: wszystkich zamowien w API: {data.get('totalCount')}")
    if forms:
        bought = [li.get("boughtAt") for li in forms[0].get("lineItems", [])]
        print("Najstarsze zamowienie w API, data zakupu:", min(bought))
