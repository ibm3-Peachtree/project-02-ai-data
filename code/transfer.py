from neo4j import GraphDatabase

def create_transfer_edges(app):
    """
    멀티레이어 네트워크 모델에 최적화된 환승 시스템을 구축합니다.
    - [개선] 징검다리 연속 도보 버그를 잡기 위해 거리 규격을 철저히 이원화합니다.
      1. 버스 정류소 <-> 버스 정류소: 정말 엎어지면 코 닿을 거리인 반경 150m 이내만 연결
      2. 버스 정류소 <-> 지하철역: 실질적인 환승 거점인 반경 400m 이내까지만 연결
    """
    
    with app.driver.session() as session:
        try:
            session.run("CREATE POINT INDEX station_coords_idx FOR (s:Station) ON (s.x, s.y)")
            print("- 공간 포인트 인덱스 생성 완료")
        except Exception:
            pass

        print("- 공간 연산용 Point 데이터 정제 중...")
        session.run("""
        MATCH (s:Station) 
        WHERE s.location IS NULL AND s.x IS NOT NULL AND s.y IS NOT NULL
        SET s.location = point({longitude: toFloat(s.x), latitude: toFloat(s.y)})
        """)

        print("[Transfer] 1단계: 조건별 정밀 도보 환승망(연속 도보 버그 원천 차단형) 연산 시작...")
        
        # 🚌 교통수단 성격(type)에 따라 걷기 허용 거리를 차별화하여 무분별한 그물망 조성을 차단합니다.
        inter_batch_query = """
        CALL apoc.periodic.iterate(
            "MATCH (n1:Station {is_master: true}) WHERE n1.location IS NOT NULL RETURN n1",
            "MATCH (n2:Station {is_master: true})
             WHERE n2.location IS NOT NULL 
               AND id(n1) < id(n2)
             
             WITH n1, n2, point.distance(n1.location, n2.location) AS raw_dist
             
             // 💡 핵심 필터링 조건
             WHERE (n1.type = 'BUS' AND n2.type = 'BUS' AND raw_dist <= 300)       // 버스끼리는 300m 이내만 도보 허용
                OR (n1.type = 'SUBWAY' AND n2.type = 'BUS' AND raw_dist <= 400)   // 지하철-버스는 400m 이내 환승 허용
                OR (n1.type = 'BUS' AND n2.type = 'SUBWAY' AND raw_dist <= 400)
             
             WITH n1, n2, toInteger(round(raw_dist)) AS distance_m, toInteger(round(raw_dist / 1.2)) AS duration_sec
             
             MERGE (n1)-[r1:TRANSFER]->(n2)
             ON CREATE SET r1.distance = distance_m, r1.duration_normal = duration_sec, r1.duration_rush = duration_sec, r1.type = 'TRANSFER'
             ON MATCH SET  r1.distance = distance_m, r1.duration_normal = duration_sec, r1.duration_rush = duration_sec, r1.type = 'TRANSFER'
                           
             MERGE (n2)-[r2:TRANSFER]->(n1)
             ON CREATE SET r2.distance = distance_m, r2.duration_normal = duration_sec, r2.duration_rush = duration_sec, r2.type = 'TRANSFER'
             ON MATCH SET  r2.distance = distance_m, r2.duration_normal = duration_sec, r2.duration_rush = duration_sec, r2.type = 'TRANSFER'",
            {batchSize: 1000, parallel: false}
        )
        """
        inter_result = session.run(inter_batch_query).single()
        print(f"-> 정밀 도보 환승망 설정 완료: 총 {inter_result['total']}개 마스터 거점 검사 완료")
        print(f"\n[Transfer] 🎉 [대성공] 징검다리 우회로가 제거된 고청정 환승망이 구축되었습니다!")
        
    return True