FROM redis:7.4-alpine

COPY --chmod=755 infra/redis/server-entrypoint.sh /usr/local/bin/shared-redis-entrypoint.sh

USER redis

EXPOSE 6379

ENTRYPOINT ["/usr/local/bin/shared-redis-entrypoint.sh"]
CMD []
