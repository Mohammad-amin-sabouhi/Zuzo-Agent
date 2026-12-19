FROM python:3.12-slim

WORKDIR /opt/zuzo
COPY . /opt/zuzo
RUN chmod +x /opt/zuzo/zuzo /opt/zuzo/install.sh

ENV ZUZO_HOME=/data
VOLUME ["/data"]

# Connect bots first on the host (zuzo login telegram|bale), then run:
#   docker run -v zuzo-data:/data zuzo-agent serve
CMD ["./zuzo", "serve"]
