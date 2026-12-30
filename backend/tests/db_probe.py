import psycopg


def test_vector_order(database):
    with psycopg.connect(**database) as conn:
        rows = conn.execute("""
            SELECT i FROM (VALUES (1,'[0,1]'), (2,'[1,0]'), (3,'[-1,0]')) AS t(i,v)
            ORDER BY v::vector <=> '[1,0]'::vector, i
        """).fetchall()
        assert rows == [(2,), (1,), (3,)]
        conn.execute("CREATE TABLE probe(id int)")
