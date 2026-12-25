<p align="center">
  <img src="__docs__/logo.png" style="zoom:60%"/>
  <br>
  <i>Monitor przerzuca mi dane z zegarka Fitbit oraz Dietonez do google Sheets</i>
  <br>
</p>

# Web UI

Strona do odpalania Monitora (dziś / wybrany dzień) i podglądu ostatnich runów: `http://<serwer>:<LUKA>/`. Klucz to `API_KEY` z `.env`. Kod: [web/](web/) (Vue).

# Architektura

<img src="__docs__/arch.png" align="center">

# Result

![](__docs__/result.png)

Koloumny:
- "type [txt]"
- "load [%]"
- "weight [kg]"
- "Summary"

Wypełniane są ręcznie lub poza [job.py](job.py).