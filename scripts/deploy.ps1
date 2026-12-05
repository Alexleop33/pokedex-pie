# Push committed work to GitHub, pull it on the Pi, restart the Pokedex UI.
# Run from the repo folder:  .\scripts\deploy.ps1
$ErrorActionPreference = "Stop"

$dirty = git status --porcelain
if ($dirty) {
    Write-Host "You have uncommitted changes. Commit them first (they won't reach the Pi):" -ForegroundColor Yellow
    Write-Host $dirty
    exit 1
}
git push
# The card index (built on this PC with: python -m pokedex.app build-index --images)
# is too big for git; copy it to the Pi when it's newer.
if (Test-Path data\card_index.json.gz) {
    ssh pokedex "mkdir -p ~/Pokedex/data"
    scp data\card_index.json.gz pokedex:Pokedex/data/card_index.json.gz
}
ssh pokedex "git -C ~/Pokedex pull --ff-only && sudo systemctl restart pokedex && sleep 3 && systemctl is-active pokedex"
Write-Host "Deployed. Logs: ssh pokedex journalctl -u pokedex -f" -ForegroundColor Green
