# Revisão de código

- Grave é o que perde ou expõe dados: original da inbox apagado sem instalar, Memory Card, OPL ou cartão SD gravado sem backup e verificação, escrita fora da pasta base, segredo em log ou resposta, SMBv1 exposto além de `data/PS2SMB`.
- Também é grave enfraquecer uma trava: marcador do MX4SIO, `confirm=True`, bloqueio de `mx4sio`/`bdm`/`mass` no FTP, limite de extração, checagem de `Origin`.
- Todo achado cita arquivo e linha e descreve a entrada ou o estado que causa a falha. Sem isso, não relate.
- Se o mesmo erro se repete, relate o padrão uma vez e liste os lugares.
- Mudança em `docker/`, FTP ou MX4SIO: confira se o PR diz o que não foi validado em Docker ou hardware.
- Ignore `frontend/package-lock.json`, arquivos gerados e o que o CI já verifica.
- Style and naming are a Nit. Report five of those at most.
